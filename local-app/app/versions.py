"""Pin the previously approved changes and locate candidate clauses in a new contract."""
import re

CONTEXT_FIELDS = ('policy_id', 'template_id', 'specification_id', 'supplier_id', 'additional_policy_ids')
NUMBER = re.compile(r'^\s*(?:§\s*)?(\d+(?:\.\d+)*)[.)]?\s+')


def signature(text):
    number = NUMBER.match(text)
    content = NUMBER.sub('', text, count=1).casefold().replace('ё', 'е')
    return (number[1] if number else '', frozenset(re.findall(r'[а-яa-z]{3,}', content)))


def candidate(old, indexed):
    number, words = signature(old['quote'])
    ranked = []
    for clause, n, tokens in indexed:
        exact = clause['text'].strip() == old['quote'].strip()
        overlap = len(words & tokens) / max(len(words | tokens), 1)
        if exact or (overlap >= .45 and len(words & tokens) >= 2) or (n and number == n and overlap >= .25):
            ranked.append((2 if exact else overlap + (.1 if n and number == n else 0), clause))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    response = dict(old=old, current=None, state='Пункт не найден')
    if not ranked:
        return response
    if len(ranked)>1 and ranked[0][0]-ranked[1][0]<.05:
        return dict(response, state='Несколько похожих пунктов')
    score, clause = ranked[0]
    return dict(response, current=dict(clause_id=clause['id'], quote=clause['text'][:4000]),
                state='Без изменений' if score==2 else 'Текст изменён')


def snapshot(store, request):
    previous = store.task(request['previous_task_id'])
    if not store.approved(previous) or previous['revision'] != request['previous_revision']:
        raise ValueError('Откройте актуальную утверждённую версию предыдущей проверки.')
    old = previous['request']
    contract = store.document(request['contract_id'])
    original = store.document(old['contract_id'])
    if original['sha256'] == contract['sha256']:
        raise ValueError('Загрузите изменённый договор. Выбран тот же файл.')
    indexed = [(p, *signature(p['text'])) for p in contract['clauses']]
    changes = []
    for finding in previous['result']['findings']:
        if finding['decision'] != 'accepted':
            continue
        refs = [finding['contract'], *[r for r in finding['evidence'] if r['document_id']==original['id']]]
        changes.append(dict(id=finding['id'], title=finding['title'], suggestion=finding['suggestion'],
                            parts=[candidate(ref, indexed) for ref in refs]))
    if not changes:
        raise ValueError('В предыдущем протоколе нет принятых замечаний.')
    def sources(bundle):
        hashes = {}
        for key in CONTEXT_FIELDS:
            ids = bundle.get(key, []) if key=='additional_policy_ids' else [bundle.get(key)]
            hashes[key] = sorted(store.document(d)['sha256'] for d in ids if d)
        return hashes
    return dict(id=previous['id'], revision=previous['revision'], digest=previous['approval']['digest'],
                name=original['name'], title=old['title'], sources_changed=sources(old)!=sources(request),
                items=changes)
