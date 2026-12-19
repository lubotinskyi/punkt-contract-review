import hashlib
import json
import re
import uuid
from .terms import conflicts, reference
from pathlib import Path
from decimal import Decimal
from .conditions import amounts, numeric_checks
from .pdf_reader import read_pdf, SECTION
from .word_reader import read_word
from .retrieval import search

ROLES={'contract','template','policy','specification','suppliers'}

def parse_document(name, data, role):
    if role not in ROLES: raise ValueError('Неизвестный тип документа')
    if len(data)>8*1024*1024: raise ValueError('Файл больше 8 МБ')
    suffix=Path(name).suffix.lower()
    warnings = []
    if suffix in {'.txt','.md','.json','.csv'}:
        blocks = [(line.strip(), None, None, None) for line in data.decode('utf-8-sig').splitlines() if line.strip()]
    elif suffix == '.docx':
        blocks = read_word(data, warnings)
    elif suffix == '.pdf':
        blocks = read_pdf(data, warnings)
    else:
        raise ValueError('Поддерживаются DOCX, PDF, TXT, MD, CSV и JSON')
    if not blocks:
        raise ValueError('Не найден текст документа. Для скана загрузите PDF.')
    if sum(len(b[0]) for b in blocks)>120000 or len(blocks)>400:
        raise ValueError('Превышен лимит 120 000 символов / 400 фрагментов')
    clauses = []
    section = None
    for i, (text, page, location, end) in enumerate(blocks,1):
        if SECTION.match(text) and len(text)<160 and not (location or '').startswith('табл.'):
            section = text
        clause = {'id':f'p{i}', 'text':text, 'page':page, 'location':location or None}
        if location=='OCR' and re.search(r'(?<!\w)\d+(?:[,.]\d+)?[0оo]\s*[/\\]\s*[0оo](?!\w)',text,re.I):
            clause['ocr_warning']='Похоже, OCR неверно прочитал знак процента. Сверьте число со сканом.'
            warnings.append(f'Стр. {page}. '+clause['ocr_warning'])
        if section:
            clause['section'] = section
        if end != page:
            clause['page_end'] = end
        clauses.append(clause)
    return {'id':uuid.uuid4().hex,'name':Path(name).name,'role':role,'sha256':hashlib.sha256(data).hexdigest(),
            'clauses':clauses,'text':'\n'.join(c['text'] for c in clauses),'format':suffix,'warnings':warnings}

def normalized(s):
    return re.sub(r'\s+',' ',s).strip()

def verify_citation(c,docs,allowed_roles=None):
    d=docs.get(c.document_id)
    if not d or (allowed_roles and d['role'] not in allowed_roles): return False
    p=next((p for p in d['clauses'] if p['id']==c.clause_id),None)
    return bool(p and normalized(c.quote) and normalized(c.quote) in normalized(p['text']))

def citation(d,p):
    return reference(d,p)

def delivery_exceptions(contract, policy):
    """Compare explicit calendar-day exceptions measured from signing."""
    limits = amounts(policy)['delivery']
    if len(limits) != 1:
        return []
    limit = limits[0]
    rule = limit['source']['quote'].lower()
    if not all(part in rule for part in ('не более', 'календар', 'с даты подписания')):
        return []
    tens = {'двадцать': 20, 'тридцать': 30, 'сорок': 40, 'пятьдесят': 50}
    ordinal = {'первый': 1, 'второй': 2, 'третий': 3, 'четвёртый': 4,
               'пятый': 5, 'шестой': 6, 'седьмой': 7, 'восьмой': 8, 'девятый': 9}
    day = r'(?:([0-9]+)(?:-й)?|(' + '|'.join(tens) + r')\s+(' + '|'.join(ordinal) + '))'
    pattern = re.compile(r'(?:передача|поставка|отгрузка)[^.\n]{0,60}?допускается\s+на\s+' + day
                         + r'\s+календарный\s+день\s+с\s+даты\s+подписания', re.I)
    deviations = []
    for clause in contract['clauses']:
        match = pattern.search(clause['text'].lower())
        if match:
            number = int(match[1]) if match[1] else tens[match[2]] + ordinal[match[3]]
            if number > Decimal(limit['value']):
                deviations.append((citation(contract, clause), number, limit))
    return deviations


def delivery_deadline_conflicts(contract):
    return [(f['contract'], f['evidence'][0]) for f in conflicts(contract)
            if f['id'].startswith('delivery-conflict-')]


def inn_valid(s):
    if not s.isdigit() or len(set(s))==1 or len(s) not in (10,12): return False
    def checksum(weights): return str(sum(int(s[i])*w for i,w in enumerate(weights))%11%10)
    if len(s)==10: return checksum([2,4,10,3,5,9,4,6,8])==s[9]
    return checksum([7,2,4,10,3,5,9,4,6,8])==s[10] and checksum([3,7,2,4,10,3,5,9,4,6,8])==s[11]

def lookup_supplier(contract,suppliers=None):
    from .terms import facts
    details = [f for f in facts(contract) if f.scope=='поставщик']
    inns = {f.value:f for f in details if f.key=='inn'}
    if len(inns)!=1:
        invalid=next((p for p in contract['clauses'] if re.search(r'ИНН\s*(?:поставщика)?\s*[:№]?\s*\d+',p['text'],re.I)
                      and 'покупател' not in p['text'].lower()),None)
        if invalid and not inns:
            return dict(status='invalid',source=citation(contract,invalid),reason='Проверьте длину и формат ИНН поставщика.')
        return {'status':'unresolved','reason':'ИНН отсутствует или неоднозначен'}
    inn,fact=next(iter(inns.items()))
    source=reference(contract,next(p for p in contract['clauses'] if p['id']==fact.clause),fact.offset)
    result={'inn':inn,'source':source}
    if not inn_valid(inn):
        return dict(result,status='invalid',reason='Не прошла контрольная сумма ИНН')
    if not suppliers:
        return dict(result,status='unresolved',reason='Справочник не загружен')
    records=[citation(suppliers,p) for p in suppliers['clauses'] if re.search(r'(?<!\d)'+inn+r'(?!\d)',p['text'])]
    if not records:
        return dict(result,status='missing',reason='Поставщик не найден в локальном справочнике')
    result['records']=records[:8]
    columns=re.split(r'[;,|\t]',suppliers['clauses'][0]['text'].lower())
    for key,label in [('kpp','кпп'),('bic','бик'),('account','р/с')]:
        index=next((i for i,name in enumerate(columns) if name.strip()==label),None)
        field=next((f for f in details if f.key==key),None)
        if not field or index is None:
            continue
        choices={row[index].strip() for r in records if len(row:=re.split(r'[;,|\t]',r['quote']))>index}
        if choices and field.value not in choices:
            item=next(p for p in contract['clauses'] if p['id']==field.clause)
            result['source']=reference(contract,item,field.offset)
            return dict(result,status='mismatch',reason=label.upper()+' не совпадает с записью по ИНН в справочнике.')
    return dict(result,status='found')


def validate_result(result,docs,contract):
    errors=[];seen=set()
    conflict_pairs = None
    for f in result.findings:
        if f.id in seen: errors.append(f'Повторный id {f.id}')
        seen.add(f.id)
        if f.contract.document_id!=contract['id'] or not verify_citation(f.contract,docs,{'contract'}):errors.append(f'{f.id}: нет точной цитаты договора')
        if f.category in {'нарушение','на согласование'} and not f.evidence:errors.append(f'{f.id}: нет основания')
        for e in f.evidence:
            if e.document_id == contract['id']:
                if conflict_pairs is None:
                    conflict_pairs = {item['id']:(item['contract'],item['evidence'][0]) for item in conflicts(contract)}
                pair = (f.contract.model_dump(), e.model_dump())
                if (f.category == 'на согласование' and len(f.evidence) == 1
                        and conflict_pairs.get(f.id) == pair
                        and verify_citation(e, docs, {'contract'})):
                    continue
                errors.append(f'{f.id}: пункт договора не подтверждает внешнюю норму. Укажите пункт положения или другого документа основания.')
            elif not verify_citation(e,docs,{'policy','template','specification','suppliers'}):
                errors.append(f'{f.id}: неверная ссылка или цитата основания')
    for rule in result.rule_checks:
        if not verify_citation(rule.basis, docs, {'policy'}):
            errors.append(f'{rule.id}: неверная цитата положения')
        if rule.evidence and not verify_citation(rule.evidence, docs, {'contract'}):
            errors.append(f'{rule.id}: неверная цитата договора')
    ids={p['id'] for p in contract['clauses']}
    reviewed=set(result.reviewed_clause_ids)
    if not reviewed<=ids:errors.append('Неизвестные номера проверенных пунктов')
    missing=sorted(ids-reviewed)
    return {'valid':not errors,'errors':errors,'unreviewed_clause_ids':missing}
