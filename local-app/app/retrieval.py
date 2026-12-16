"""Local retrieval. Similarity ranks candidates and never establishes compliance."""
import os
import re
import threading
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

ROOT = Path(__file__).resolve().parents[1] / 'data' / 'minilm-v1'
WEIGHTS = ROOT / 'model_quint8_avx2.onnx'
ENABLED = (os.getenv('CONTRACT_SEMANTIC_MODEL') != 'off' and WEIGHTS.is_file()
           and (ROOT / 'tokenizer.json').is_file()
           and all(find_spec(name) is not None for name in ('onnxruntime','tokenizers')))
LOCK = threading.Lock()
METHOD = 'local_hybrid_semantic_tfidf' if ENABLED else 'local_char_tfidf'


@lru_cache(maxsize=1)
def model():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(ROOT / 'tokenizer.json'))
    tok.enable_truncation(max_length=128, stride=16)
    tok.enable_padding(pad_id=tok.token_to_id('<pad>'), pad_token='<pad>')
    config = ort.SessionOptions()
    config.intra_op_num_threads = 2
    return tok, ort.InferenceSession(str(WEIGHTS), config, providers=['CPUExecutionProvider'])


def normalize(rows):
    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)


@lru_cache(maxsize=16)
def vectors(texts):
    # Cache only in process. Exact content, including order, is the cache key.
    with LOCK:
        tok, session = model()
        chunks = []
        for i, encoding in enumerate(tok.encode_batch(list(texts))):
            chunks.extend((i, part) for part in [encoding, *encoding.overflowing])
        rows = np.zeros((len(texts), 384), dtype=np.float32)
        for offset in range(0, len(chunks), 16):
            batch = chunks[offset:offset+16]
            values = {name:np.asarray([getattr(part, attr) for _, part in batch], dtype=np.int64)
                      for name, attr in [('input_ids','ids'), ('attention_mask','attention_mask'),
                                         ('token_type_ids','type_ids')]}
            hidden = session.run(None, {v.name:values[v.name] for v in session.get_inputs()})[0]
            masked = hidden * values['attention_mask'][:,:,None].astype('float32')
            np.add.at(rows, [i for i,_ in batch], masked.sum(axis=1))
        return normalize(rows)


def clean(text):
    return re.sub(r'^\s*(?:п(?:ункт)?\.?\s*|§\s*)?\d+(?:\.\d+)*[.)]\s+', '', text, flags=re.I).lower().replace('ё','е')


# Domain signals help distinguish what is being measured from its timing trigger.
TOPICS = {
    'advance': r'аванс|предоплат|до (?:начала )?(?:отгрузки|поставки|передачи).{0,60}(?:%|перечисл|плат)',
    'payment': r'\bоплат|окончательн\w* расч[её]т|перечисл\w* (?:деньги|средств|денежн)',
    'warranty': r'гаранти|устран\w* (?:дефект|недостат)',
    'cost': r'(?:общ\w+|итогов\w+) (?:цен|стоимост|сумм)|сумма договора|итого\b',
    'supplier': r'\bинн\b|реквизит|контрагент',
    'delivery': r'срок\w* поставк|отгружа|отгрузить|передать товар|товар переда|поставка (?:осуществ|должн)',
    'acceptance': r'приемк|проверя\w* (?:количеств|качеств)|пересчит',
    'penalty': r'неустойк|штраф|\bпен[ияи]',
}


def subjects(text):
    tags = {k for k,pattern in TOPICS.items() if re.search(pattern,text)}
    if 'advance' in tags:
        tags.discard('payment')
    if re.search(r'(?:после|со дня|с даты) приемк',text) and not re.search(r'количеств|качеств',text):
        tags.discard('acceptance')
    return tags


def scores(left, right, hybrid):
    a, b = tuple(map(clean,left)), tuple(map(clean,right))
    if not a or not b:
        return np.zeros((len(a),len(b)))
    tf = TfidfVectorizer(analyzer='char_wb',ngram_range=(3,5),max_features=25000,dtype=np.float32)
    if not any(t.strip() for t in a+b):
        return np.zeros((len(a),len(b)))
    matrix = tf.fit_transform(a+b)
    lexical = (matrix[:len(a)] @ matrix[len(a):].T).toarray()
    if not hybrid:
        return lexical
    try:
        dense = vectors(a) @ vectors(b).T
    except Exception as exc:
        raise ValueError('Не удалось запустить MiniLM. Повторите setup-semantic.bat или выберите CONTRACT_SEMANTIC_MODEL=off.') from exc
    result = .45 * lexical + .55 * dense
    # Boost a common subject without treating the match as a legal conclusion.
    for_left, for_right = list(map(subjects,a)), list(map(subjects,b))
    for i, tags in enumerate(for_left):
        for j, other in enumerate(for_right):
            if tags & other:
                result[i,j] += .22 * (1-result[i,j])
            elif tags and other:
                result[i,j] *= .45
            elif not tags and re.fullmatch(r'(?:договор(?: поставки)?(?: №.{1,24})?|прочие условия определяются сторонами\.)',a[i]):
                result[i,j] = 0
    return result


def search(document, query, k=4):
    if not isinstance(query,str) or not query.strip() or len(query)>1000:
        raise ValueError('Нужен поисковый запрос до 1000 символов')
    if not any(ch.isalnum() for ch in query):
        return []
    clauses = document['clauses']
    values = scores([query], [c['text'] for c in clauses], ENABLED)[0]
    return [{'document_id':document['id'], **clauses[i], 'score':round(float(values[i]),4), 'retrieval':METHOD}
            for i in np.argsort(-values, kind='stable')[:min(k,8)] if values[i] > (.18 if ENABLED else .01)]


def alignment(contract, template, rules, hybrid=None):
    if hybrid is None:
        hybrid = ENABLED
    clauses = contract['clauses']
    form = template['clauses']
    texts = [c['text'] for c in clauses]
    policy = scores(texts, [r.requirement for r in rules.values()], hybrid)
    standard = scores(texts, [c['text'] for c in form], hybrid)
    # A payment due after acceptance does not describe the acceptance procedure.
    for j,key in enumerate(rules):
        if key.endswith(('-quantity','-quality')):
            for i,text in enumerate(texts):
                if re.search(r'(после|со дня|с даты) приемк',clean(text)) and 'acceptance' not in subjects(clean(text)):
                    policy[i,j] = 0
    ids = list(rules)
    form_ids = [c['id'] for c in form]
    contract_ids = [c['id'] for c in clauses]
    def best(row, keys):
        return [keys[i] for i in np.argsort(-row, kind='stable')[:2] if row[i] >= (.23 if hybrid else .08)]
    return {
        'method': 'MiniLM + TF-IDF' if hybrid else 'TF-IDF',
        'by_clause': {key:{'rules':best(policy[i],ids), 'template':best(standard[i],form_ids)}
                      for i,key in enumerate(contract_ids)},
        'by_rule': {key:best(policy[:,i],contract_ids) for i,key in enumerate(ids)},
        'by_template': {key:best(standard[:,i],contract_ids) for i,key in enumerate(form_ids)},
    }
