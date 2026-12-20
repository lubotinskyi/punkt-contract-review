import json
import re
import time
from pydantic import ValidationError
from .models import ReviewResult, Finding
from .giga import RateLimitError
from .recheck import comparison_packet, apply_comparisons, exact_excerpt, RECHECK_GUIDE, source_repair, REPAIR_GUIDE
from .retrieval import alignment
from .diagnostics import safe_message, diagnosis as failure_report, issue_locations
from .conditions import arithmetic, numeric_finding
from .audit import pack_context, coverage, local_matrix, matrix_findings, without_commands, warnings, topic, protect_scan_values
from .terms import conflicts, unresolved_references, linked_clauses, clause_numbers, obligation_hints
from .rule_checks import CLASSIFICATION_GUIDE, SECURITY_GUIDE, policy_rules, add_missing_findings
from .documents import citation, delivery_exceptions, search, numeric_checks, lookup_supplier, validate_result

INSTRUCTIONS=SECURITY_GUIDE+(
    'Ты помощник юриста по договорам поставки. Используй только приложенные нормы. '
    'Проверь все пункты contract_outline, включая исключения, пропуски и противоречия. '
    'При full_contract=true текст договора уже полный, не перечитывай пункты. '
    'Если сведений достаточно, сразу вызови finish_review с result. Иначе сам выбери поиск или чтение. '
    'Сокращённые partial прочитай перед выводом. Не подтверждай отсутствие по неполному тексту. '
    'В reviewed_clause_ids перечисли каждый фактически изученный id отдельно, включая проверенные без замечаний. '
    'Сервер автоматически добавит confirmed_findings. Не дублируй расчёты, справочник, пропуски и график выплат. '
    'В rule_checks верни все open_rules и только новые исключения к checked_rules. '
    'id бери из rules, clause_id из договора. В additional_findings добавь только новые отклонения, иначе []. '
    'Для evidence копируй rules[id].basis. Не добавляй вторую ссылку без отдельного основания. '
    'НИКОГДА не используй для замечания номера f1, f2, finding-1 или id правила. Используй delivery, payment, '
    'advance, warranty, total, acceptance, supplier, obligation или injection, для повтора добавь -2. '
    'Не утверждай протокол. Для решения требуется юрист. ')


def function(name,description,properties,required):
    return {'type':'function','name':name,'description':description,'parameters':{'type':'object','properties':properties,'required':required,'additionalProperties':False},'strict':False}

TOOLS=[
 function('read_clause','Получить недостающий текст partial или отсутствующий фрагмент документа. При full_contract=true весь договор уже дан.',{'document_id':{'type':'string'},'clause_id':{'type':'string'}},['document_id','clause_id']),
 function('search_contract','Найти исключения и другие пункты договора по теме',{'query':{'type':'string'}},['query']),
 function('search_specification','Найти строку спецификации по товару или условию',{'query':{'type':'string'}},['query']),
 function('search_template','Найти соответствующие пункты типового договора',{'query':{'type':'string'}},['query']),
 function('search_policy','Найти правила и исключения в положении о закупках',{'query':{'type':'string'}},['query']),
 function('check_numbers','Проверить числовые ограничения и сумму против спецификации',{},[]),
 function('lookup_supplier','Проверить ИНН и запись в справочнике',{},[]),
 function('validate_findings','Проверить ссылки и структуру до завершения',{'result':{'type':'object'}},['result']),
 function('finish_review','Завершить проверку с JSON результатом',{'result':{'type':'object'}},['result']),
]

def giga_tools(rules,document_names=()):
    # GigaChat needs the shape of result inside the function, including rule_checks.
    schema = ReviewResult.model_json_schema()
    definitions = schema.pop('$defs')
    # Property names such as "title" must survive the removal of schema annotations.
    def shape(obj):
        if '$ref' in obj:
            return shape(definitions[obj['$ref'].split('/')[-1]])
        if 'anyOf' in obj:
            return shape(next(item for item in obj['anyOf'] if item.get('type') != 'null'))
        result = {k: obj[k] for k in ('type', 'required', 'enum') if k in obj}
        if 'properties' in obj:
            result['properties'] = {k: shape(v) for k, v in obj['properties'].items()}
        if 'items' in obj:
            result['items'] = shape(obj['items'])
        return result
    result_schema = shape(schema)
    result_schema['properties']['reviewed_clause_ids']['description'] = (
        'Все фактически изученные id из contract_outline, включая пункты без замечаний. '
        'Каждый id отдельно. Не отмечай фрагменты, которые видел только частично.')
    finding_schema = result_schema['properties']['findings']['items']['properties']
    for ref in (finding_schema['contract'],finding_schema['evidence']['items']):
        ref['properties'].pop('quote',None)
        ref['required']=['document_id','clause_id']
    # Only one contract is in scope. Other documents must always be identified explicitly.
    finding_schema['contract']['properties'].pop('document_id')
    finding_schema['contract']['required']=['clause_id']
    if document_names:
        finding_schema['evidence']['items']['properties']['document_id']['enum']=[
            key for key in document_names if key!='contract']
    finding_schema.pop('decision',None)
    finding_schema['id']['description'] = 'Ключ темы: ' + ', '.join([*TOPICS, 'obligation', 'injection']) + '. Для второй самостоятельной проблемы той же темы добавь -2. Не используй id правила.'
    additions=result_schema['properties'].pop('findings')
    additions['description']='Только НОВЫЕ замечания сверх confirmed_findings. Если новых нет, верни [].'
    result_schema['properties']['additional_findings']=additions
    result_schema['required'].remove('findings')
    result_schema['required'].extend(['additional_findings','rule_checks'])
    result_schema['properties']['rule_checks']['items'] = {
        'type': 'object', 'properties': {'id': {'type': 'string', 'enum': list(rules),
            'description': 'Точный ключ из словаря rules. Номер или ID пункта договора указывай в clause_id.'},
            'status': {'type': 'string', 'enum': ['соответствует', 'расхождение', 'недостаточно данных']},
            'clause_id': {'type': 'string', 'description': 'Пункт договора, например p4. Опусти, если не найден.'},
            'explanation': {'type': 'string'}}, 'required': ['id', 'status', 'explanation']}
    # Ask for evidence and justification before the verdict, then draft cards.
    row = result_schema['properties']['rule_checks']['items']['properties']
    row['explanation']['description'] = 'Что требует норма и что фактически разрешает или обязывает сделать договор? Назови конкретное различие либо эквивалентность.'
    row['status'] = row.pop('status')
    fields = result_schema['properties']
    result_schema['properties'] = {'rule_checks':fields.pop('rule_checks'), **fields}
    return [function(t['name'], t['description'], {'result': result_schema},
                     [] if t['name'] == 'finish_review' else ['result'])
            if t['name'] in ('validate_findings', 'finish_review') else t for t in TOOLS]


def expand_rules(payload, rules, contract):
    clauses = {p['id']: p for p in contract['clauses']}
    rows = []
    for row in payload.get('rule_checks', []):
        if 'basis' in row:
            rows.append(row)
            continue
        rule = rules.get(row.get('id'))
        if rule is None:
            raise ValueError(f'Недопустимый rule_checks[].id {row.get("id")!r}. Оставь только: ' + ', '.join(rules))
        clause_id = row.get('clause_id')
        if clause_id and clause_id not in clauses:
            raise ValueError('Неизвестный пункт договора: ' + str(clause_id))
        evidence = citation(contract, clauses[clause_id]) if clause_id else None
        rows.append(dict(rule.model_dump(), status=row['status'], evidence=evidence, explanation=row['explanation']))
    return dict(payload, rule_checks=rows)


TOPICS = {
    'advance': r'предоплат|аванс', 'warranty': r'гаранти', 'total': r'общая стоимость|итогов|сумм[аыу] договор|общей стоимости',
    'payment': r'оплат|расч[её]т', 'delivery': r'срок.{0,18}поставк|передач|отгрузк|поставк',
    'acceptance': r'при[её]мк|при[её]моч', 'supplier': r'реквизит|инн|поставщик'
}


def normalize_ids(findings):
    generic = re.compile(r'(?:f[-_ ]?\d+|finding.*|p\d+(?:[-_].*)?)', re.I)
    reserved = {f.id for f in findings if not generic.fullmatch(f.id)}
    for f in findings:
        if not generic.fullmatch(f.id):
            continue
        texts = [f.title, f.evidence[0].quote if f.evidence else '']
        topic = next((topic for text in texts for topic, phrase in TOPICS.items()
                      if re.search(phrase, text, re.I)), None)
        if not topic and f.evidence:
            # Unknown company duties still have to pass the normal source checks.
            topic = 'obligation'
        if not topic:
            raise ValueError(f'findings[{f.id}].id: укажи тематический ключ вместо общего номера')
        key = topic
        suffix = 2
        while key in reserved:
            key = f'{topic}-{suffix}'
            suffix += 1
        f.id = key
        reserved.add(key)


def map_references(value,names):
    """Translate only structured document references, never the text of a clause."""
    if isinstance(value,list):
        return [map_references(item,names) for item in value]
    if not isinstance(value,dict):
        return value
    return {k:names.get(v,v) if k=='document_id' and isinstance(v,str) else map_references(v,names)
            for k,v in value.items()}


class Toolkit:
    def __init__(self,store,request):
        self.store=store;self.request=request
        self.docs={}
        for key in ['contract_id','template_id','policy_id','specification_id','supplier_id']:
            if request.get(key):self.docs[request[key]]=store.document(request[key])
        self.contract=self.docs[request['contract_id']]
        self.policy=self.docs[request['policy_id']]
        self.policies = [self.policy]
        for doc_id in request.get('additional_policy_ids', []):
            self.docs[doc_id] = store.document(doc_id)
            self.policies.append(self.docs[doc_id])
        self.template=self.docs[request['template_id']]
        self.spec=self.docs.get(request.get('specification_id'))
        self.suppliers=self.docs.get(request.get('supplier_id'))
        self.computed={}
        self.model_ids={key:doc['role'] for key,doc in self.docs.items()}
        for number,policy in enumerate(self.policies[1:],2):
            self.model_ids[policy['id']]='policy'+str(number)
        self.document_ids={alias:key for key,alias in self.model_ids.items()}

    def restore_quotes(self, value):
        if isinstance(value, list):
            return [self.restore_quotes(item) for item in value]
        if not isinstance(value, dict):
            return value
        if 'document_id' in value and 'clause_id' in value:
            document = self.docs.get(value['document_id'])
            if document and document['role']=='policy' and isinstance(value['clause_id'], str):
                # Do not let a rule alias move a quote to a different policy.
                key = value['clause_id']
                if key.endswith(('-quantity', '-quality')) or key.startswith('r'):
                    rule = policy_rules(self).get(key)
                    if rule and rule.basis.document_id == document['id']:
                        value = dict(value, clause_id=rule.basis.clause_id)
            clause = next((p for p in document['clauses'] if p['id'] == value['clause_id']), None) if document else None
            if clause:
                return dict(value, quote=clause['text'][:4000])
        return {key: self.restore_quotes(item) for key, item in value.items()}

    def call(self,name,args):
        if name=='read_clause':
            if set(args)!={'document_id','clause_id'}:raise ValueError('Неверные аргументы чтения')
            d=self.docs.get(args['document_id'])
            if not d:raise ValueError('Документ вне текущей проверки')
            index=next((i for i,p in enumerate(d['clauses']) if p['id']==args['clause_id']),None)
            if index is None:raise ValueError('Пункт не найден')
            return {'document_id':d['id'],'clauses':d['clauses'][max(0,index-1):index+2]}
        if name in {'search_template','search_policy','search_contract','search_specification'}:
            if set(args)!={'query'}:raise ValueError('Неверные аргументы поиска')
            document={'search_template':self.template,'search_contract':self.contract,
                      'search_policy':self.policy,'search_specification':self.spec}[name]
            if not document:
                return []
            if name=='search_policy' and len(self.policies)>1:
                hits=[hit for policy in self.policies for hit in search(policy,args['query'])]
                return sorted(hits,key=lambda hit: -hit['score'])[:8]
            return search(document,args['query'])
        if name in {'check_numbers','lookup_supplier'} and args:raise ValueError('Инструмент не принимает аргументы')
        if name in ('check_numbers','lookup_supplier'):
            if name not in self.computed:
                if name=='check_numbers':
                    self.computed[name]=all_numeric_checks(self)
                else:
                    self.computed[name]=lookup_supplier(self.contract,self.suppliers)
            return self.computed[name]
        if name in {'validate_findings','finish_review'}:
            if set(args)!={'result'}:raise ValueError('Нужен result')
            result=ReviewResult.model_validate(self.restore_quotes(args['result']))
            normalize_ids(result.findings)
            args['result'] = result.model_dump()
            return validate_result(result,self.docs,self.contract)
        raise ValueError('Инструмент не разрешён')

def all_numeric_checks(kit):
    checks=numeric_checks(kit.contract,kit.policy,kit.spec)
    for number,policy in enumerate(getattr(kit,'policies',[])[1:],2):
        for check in numeric_checks(kit.contract,policy):
            if check['limits']:
                checks.append(dict(check,field=f"{check['field']}-policy{number}"))
    return checks


def demo_result(kit, checks=None, supplier=None):
    findings=[]
    checks = all_numeric_checks(kit) if checks is None else checks
    findings.extend(item for c in checks if (item:=numeric_finding(c)))
    findings.extend(arithmetic(kit.contract,kit.policy,kit.spec,getattr(kit,'policies',[])[1:]))
    for n, policy in enumerate(getattr(kit,'policies',[kit.policy]),1):
        for ref, day, limit in delivery_exceptions(kit.contract, policy):
            suffix = '' if n==1 else f'-policy{n}'
            findings.append(dict(id='delivery-exception-'+ref['clause_id']+suffix,title='Исключение из срока поставки',
                category='нарушение', explanation=f"Пункт разрешает передачу на {day}-й календарный день, предел по положению — {limit['value']} дней.",
                contract=ref, evidence=[limit['source']], suggestion=f"Установить срок передачи этой партии не позднее {limit['value']}-го календарного дня с даты подписания договора.", decision='pending'))
    findings.extend(conflicts(kit.contract))
    findings.extend(unresolved_references(kit.contract))
    supplier=lookup_supplier(kit.contract,kit.suppliers) if supplier is None else supplier
    if supplier['status'] in {'missing','invalid','mismatch'}:
        findings.append({'id':'supplier','title':'Проверка поставщика','category':'нужны данные','explanation':supplier['reason'],
                         'contract':supplier['source'],'evidence':supplier.get('records',[]),'suggestion':'Проверить реквизиты вручную.','decision':'pending'})
    limits=['Смысловая проверка и поиск пропущенных условий не выполнены.','Распознаются только поддерживаемые форматы числовых условий.']
    if len(findings)>200:
        limits.append(f'Показаны первые 200 замечаний из {len(findings)}. Для проверки оставшихся разделите документ.')
    return ReviewResult(summary='Выполнена проверка по формализованным правилам.',
                        findings=findings[:200],reviewed_clause_ids=[],limitations=limits)

# Match explicit subjects at the start of a clause. Words in timing qualifiers
# such as «после приёмки» do not change the subject of a payment clause.
RULE_SUBJECT = re.compile(
    r'^\s*(?:п(?:ункт)?\.?\s+)?(?:\d+(?:\.\d+)*[.)]?\s+)?'
    r'(?:срок(?:и)?\s+)?(?P<subject>поставк\w*|оплат\w*|предоплат\w*|аванс\w*|'
    r'гаранти\w*|(?:общая\s+стоимость|сумма\s+договора)|(?:порядок\s+)?при[её]мк\w*)\b',
    re.I,
)


def rule_subject(text):
    # A unilateral price change is a distinct subject. A mixed clause with
    # a real deadline must still be examined for delivery exceptions.
    if (re.search(r'односторонн\w*[^.;]{0,40}(?:измен|менять|повыш)\w*\s+цен',text,re.I)
            and not re.search(r'срок|поставк|переда|достав|оплат|отгруз|дн[яеи]|день',text,re.I)):
        return 'change'
    match = RULE_SUBJECT.match(text)
    if match:
        name = match['subject'].lower()
        return next((key for key, pattern in TOPICS.items() if re.match(pattern, name, re.I)), None)
    return None


def reconcile_rules(result, kit, rules, draft):
    normalize_ids(result.findings)
    # A model occasionally prints the internal id (e.g. p9) as "пункт 9 договора".
    # Correct only an impossible number for the cited clause, never an existing
    # cross-reference, a policy number, a date or the text of the citation itself.
    labels=clause_numbers(kit.contract)
    printed={group[0]['id']:n for n,group in labels.items() if len(group)==1}
    def prose(text,ref):
        if not ref or ref.document_id!=kit.contract['id'] or ref.clause_id not in printed:
            return text
        internal=ref.clause_id.removeprefix('p')
        if not internal.isdigit() or internal in labels:
            return text
        return re.sub(rf'(\bпункт(?:а|е|ом|у)?\s+|\bп\.\s*|§\s*)p?{internal}(?=\s+(?:настоящего\s+)?договора\b)',
                      lambda m:m[1]+printed[ref.clause_id],text,flags=re.I)
    for item in result.findings:
        item.explanation=prose(item.explanation,item.contract)
    supplied = {}
    contract_clauses = {clause['id']: clause['text'] for clause in kit.contract['clauses']}
    for row in result.rule_checks:
        expected = rules.get(row.id)
        if expected is None:
            raise ValueError(f'Модель сослалась на отсутствующее правило ({row.id}). Используй ключ из rules.')
        label=re.match(r'^\s*(\d+(?:\.\d+)*)[.)]\s',expected.basis.quote)
        rule_name=('§ '+label[1]+' положения ' if label else 'правило ')+f'({row.id})'
        if row.id in supplied:
            # Separate lots can produce one row per shipment. Collapse only when
            # every cited deadline independently passed the same policy limit.
            prev=supplied[row.id]
            if (prev.status==row.status=='соответствует' and prev.basis==row.basis==expected.basis
                    and prev.evidence and row.evidence and prev.evidence!=row.evidence
                    and rule_subject(expected.requirement)=='delivery'):
                verified=[c['observed'][0]['source'] for c in kit.call('check_numbers',{})
                          if re.fullmatch(r'delivery-\d+',c['field']) and c['status']=='ok'
                          and c['limits'][0]['source']==expected.basis.model_dump()]
                if all(e.model_dump() in verified for e in (prev.evidence,row.evidence)):
                    if any(r.id==row.id and r.status=='соответствует' for r in draft.rule_checks):
                        continue
            raise ValueError(f'Модель повторила {rule_name} в матрице. Объедини выводы по всем пунктам договора в одну строку rule_checks.')
        if expected.basis != row.basis:
            raise ValueError(f'Для {rule_name} модель указала другой источник. Сверь document_id и clause_id с rules[{row.id}].basis.')
        if row.status in ('соответствует', 'расхождение') and row.evidence is None:
            raise ValueError(f'rule_checks[{row.id}].clause_id: укажи существующий пункт договора для статуса {row.status}.')
        if row.evidence and row.evidence.document_id == kit.contract['id']:
            expected_subject = rule_subject(expected.requirement)
            actual_subject = rule_subject(contract_clauses.get(row.evidence.clause_id, ''))
            if expected_subject and actual_subject and expected_subject != actual_subject:
                supplied[row.id] = expected.model_copy(update={
                    'explanation': 'Ссылка модели относится к другой теме. Требуется проверка этого правила.'
                })
                continue
        supplied[row.id] = row.model_copy(update={'requirement': expected.requirement,
                                                  'explanation': prose(row.explanation,row.evidence)})
    # Only trust local rows computed by this process, never rows returned by the client.
    for local in draft.rule_checks:
        if local.id not in rules or local.status=='не проверено':
            continue
        model_row=supplied.get(local.id)
        if (model_row and local.status=='недостаточно данных' and topic(local)=='total'
                and model_row.evidence==local.evidence
                and any(f.id.startswith('written-') and f.contract==local.evidence for f in draft.findings)
                and any(c['field']=='total' and c['status']=='ok' for c in kit.call('check_numbers',{}))):
            # A matching numerical total with conflicting words needs clarification.
            supplied[local.id]=local
            continue
        if (not model_row or model_row.status in (local.status,'не проверено') or local.status=='расхождение' or
                (local.status=='соответствует' and model_row.status=='недостаточно данных' and
                 topic(local) in ('units','acceptance','supplier','total')) or
                (local.status=='недостаточно данных' and model_row.status=='соответствует')):
            supplied[local.id]=local
    result.rule_checks = [supplied.get(key, row).model_copy(deep=True) for key, row in rules.items()]
    confirmed_pairs = [(row['observed'][0]['source'], [row['limits'][0]['source']])
                       for row in kit.call('check_numbers', {}) if row['status'] == 'ok']
    result.findings = [finding for finding in result.findings
                       if (finding.contract.model_dump(), [ref.model_dump() for ref in finding.evidence])
                       not in confirmed_pairs]
    # Keep server-verified findings for the same ID; the model cannot replace their citations.
    authoritative_ids = {finding.id for finding in draft.findings}
    schedule=next((f for f in draft.findings if f.id=='schedule'),None)
    kept=[]
    for f in result.findings:
        if (schedule and f.category==schedule.category and f.contract in (schedule.contract,*schedule.evidence)
                and re.sub(r'-\d+$','',f.id) in ('schedule','payment','advance')
                and re.search(r'100\s*%|сто процент|в сумме да[юеё]т|не распределен|(?:аванс|предоплат).{0,95}(?:остат[ок]|окончательн).{0,50}(?:сумм|итог|вместе)',
                              f.title+' '+f.explanation,re.I)
                and f.evidence and all(rule_subject(ref.quote)=='advance' for ref in f.evidence)
                and (any((schedule.contract.model_dump(),[ref.model_dump()]) in confirmed_pairs for ref in f.evidence)
                     or any(a.id=='advance' and a.contract==schedule.contract and a.evidence==f.evidence
                            for a in draft.findings))):
            # An allowed advance and an incomplete payment schedule are separate checks.
            continue
        if f.id in authoritative_ids:
            local=next(item for item in draft.findings if item.id==f.id)
            if f.id=='supplier' and all(e.document_id==kit.contract['id'] for e in f.evidence):
                continue
            # A conflict ID encodes the two clauses. Repeating it with external
            # citations cannot turn that pair into an independent policy issue.
            if ('-conflict-' in local.id and local.category==f.category
                    and f.contract in (local.contract,*local.evidence)):
                continue
            if f.contract==local.contract and (not f.evidence or local.evidence==f.evidence):
                continue
            # A second clause can create a genuine exception to the same rule.
            suffix=2
            while f'{f.id}-{suffix}' in authoritative_ids|{item.id for item in result.findings}:
                suffix+=1
            f.id=f'{f.id}-{suffix}'
        kept.append(f)
    result.findings=kept
    generated_ids = {'missing-' + rule_id for rule_id in rules}
    result.findings = [f for f in result.findings if f.id not in generated_ids]
    covered_clauses = {f.contract.clause_id for f in result.findings if f.category != 'допустимо'}
    rule_topics={(row.basis.document_id,row.basis.clause_id):topic(row) or rule_subject(row.requirement)
                 for row in rules.values()}
    for finding in draft.findings:
        # Exact duplicates previously kept the model's generic ID and discarded the calculation.
        # Keep server arithmetic and its specific line reference even when the model renamed it.
        equal = [f for f in result.findings if f.contract == finding.contract
                 and f.evidence == finding.evidence and f.category == finding.category]
        if finding.id.startswith(('spec-row-', 'spec-sum', 'written-', 'vat-')):
            generic = 'vat' if finding.id.startswith('vat-') else 'total'
            for item in equal:
                if item.id in (generic, finding.id):
                    result.findings.remove(item)
            result.findings.append(finding.model_copy(deep=True))
        elif not equal:
            verified=finding.model_copy(deep=True)
            # Preserve a second, verified template citation on the original issue.
            field=re.sub(r'(?:-\d+)+$','',finding.id)
            for f in list(result.findings):
                if (f.contract!=finding.contract or f.category!=finding.category or not finding.evidence
                        or re.sub(r'(?:-\d+)+$','',f.id)!=field
                        or not all(ref in f.evidence for ref in finding.evidence)):
                    continue
                extra=[ref for ref in f.evidence if ref not in verified.evidence]
                # If the same issue repeats with unrelated clauses from the same
                # policy, do not let an extra citation change another rule's status.
                # Preserve mixed rules (e.g. guarantees on an advance) and other policies.
                if field in ('delivery','payment','advance','warranty','total','change'):
                    hint=TOPICS.get(field,r'измен|односторонн|цен')
                    extra=[ref for ref in extra if ref.document_id!=finding.evidence[0].document_id
                           or rule_topics.get((ref.document_id,ref.clause_id)) in (None,field,'units')
                           or re.search(hint,ref.quote,re.I)]
                if len(extra)+len(verified.evidence)<=8 and all(ref.document_id==kit.template['id'] for ref in extra):
                    verified.evidence.extend(extra)
                    result.findings.remove(f)
            result.findings.append(verified)
        for row in result.rule_checks:
            if topic(row)=='acceptance':
                continue
            if finding.category in ('нарушение', 'на согласование') and row.basis in finding.evidence:
                row.status, row.evidence, row.explanation = 'расхождение', finding.contract, finding.explanation
    for row in result.rule_checks:
        requirement = row.requirement.casefold()
        missing = []
        if kit.spec is None and 'спецификаци' in requirement:
            missing.append('спецификация')
        if kit.suppliers is None and 'справочник' in requirement:
            missing.append('справочник поставщиков')
        if missing:
            row.status = 'недостаточно данных'
            row.explanation = 'Для сверки требуется документ: ' + ', '.join(missing) + '.'
    for row in result.rule_checks:
        if topic(row)=='acceptance' or row.status not in ('соответствует','не проверено'):
            continue
        issue=next((f for f in result.findings if row.basis in f.evidence and f.category in ('нарушение','на согласование')),None)
        if issue:
            row.status,row.evidence,row.explanation='расхождение',issue.contract,issue.explanation
        elif row.status=='не проверено' and row.id not in supplied:
            # One explicit positive verdict is enough only for its exact rule.
            linked=[f for f in result.findings if row.basis in f.evidence]
            if len(linked)==1 and linked[0].category=='допустимо' and len(linked[0].evidence)==1:
                positive=linked[0]
                required,actual=rule_subject(row.requirement),rule_subject(positive.contract.quote)
                if not (required and actual and required!=actual):
                    row.status,row.evidence,row.explanation='соответствует',positive.contract,positive.explanation
    # A model may explain both lots but cite the compliant one in the checklist.
    # Only align a unique, single-rule issue. Never overwrite a local verdict.
    local_ids={r.id for r in draft.rule_checks if r.status!='не проверено'}
    for row in result.rule_checks:
        if row.id in local_ids or row.status!='расхождение':
            continue
        issues=[f for f in result.findings if row.basis in f.evidence
                and f.category in ('нарушение','на согласование')]
        if len(issues)==1 and issues[0].evidence==[row.basis] and issues[0].contract!=row.evidence:
            row.evidence=issues[0].contract
            row.explanation=issues[0].explanation
    protect_scan_values(kit,result)
    matrix_findings(result)
    covered_clauses.update(f.contract.clause_id for f in draft.findings if f.category=='нужны данные')
    for note in warnings(kit):
        if note not in result.limitations:
            result.limitations=[note,*result.limitations[:99]]
    add_missing_findings(result, kit, covered_clauses)
    return ReviewResult.model_validate(result.model_dump())


def repeated_calculation(item, known, kit, rules):
    """Only keep the server's copy of the exact calculation. Never repair arbitrary evidence."""
    ref = item.get('contract')
    if not isinstance(ref, dict) or ref.get('document_id') != kit.contract['id']:
        return None
    source = ref.get('clause_id')
    evidence = item.get('evidence')
    if not isinstance(evidence, list) or not all(isinstance(r, dict) for r in evidence):
        return None
    local = known.get(item.get('id'))
    # A missing start date can affect several lots. Keep the one verified request
    # only if every reference belongs to this comparison.
    if item.get('category')=='нужны данные' and re.search(
            r'дат\w* (?:начала|подписан|заключен)|отсч[её]т',str(item.get('explanation')),re.I):
        for check in kit.call('check_numbers',{}):
            if not check.get('missing_signing') or check['field'] not in known:
                continue
            entries=[*check['observed'],*check.get('other_dates',[])]
            related={(e['source']['document_id'],e['source']['clause_id']) for e in entries}
            allowed=related|{(e.document_id,e.clause_id) for e in known[check['field']].evidence}
            if ((kit.contract['id'],source) in related
                    and all((e.get('document_id'),e.get('clause_id')) in allowed for e in evidence)):
                return check['field']
    # Only the verified calculation survives. An additional specification
    # total may describe the same line, but arbitrary line IDs must still fail.
    if kit.spec and (re.search(r'сумм|итог|строк|спецификац|расч[её]т',str(item.get('title')),re.I)
                     or (local and local.id.startswith('spec-row-'))):
        refs={(r.get('document_id'),r.get('clause_id')) for r in evidence}
        refs.discard((kit.contract['id'],source))
        for calc in known.values():
            if not calc.id.startswith(('spec-row-','spec-sum')) or calc.contract.clause_id!=source:
                continue
            if calc is local and not refs:
                return calc.id
            if item.get('category')!='нужны данные':
                continue
            line={(r.document_id,r.clause_id) for r in calc.evidence}
            if line and line<=refs:
                totals={(kit.spec['id'],p['id']) for p in kit.spec['clauses']
                        if re.match(r'\s*(?:итого|всего)\b',p['text'],re.I)}
                if refs-line<=totals:
                    return calc.id
    # A calculation inside one clause has no independent external basis.
    # A different clause, fee or actual policy citation must still be examined.
    text=str(item.get('title'))+' '+str(item.get('explanation'))
    for prefix,alias,pattern in (('written-','total','пропись|словами|словесн'),('vat-','vat','НДС')):
        calc=known.get(prefix+str(source))
        if not calc or not (item.get('id')==calc.id or (item.get('id')==alias and re.search(pattern,text,re.I))):
            continue
        allowed={(kit.contract['id'],source)}
        if evidence:
            # Matching totals do not independently prove a tax or words/digits issue.
            for check in kit.call('check_numbers',{}):
                if (check['field']=='total' and check['status']=='ok'
                        and check['observed'][0]['source']['clause_id']==source):
                    basis=check['limits'][0]['source']
                    allowed.add((basis['document_id'],basis['clause_id']))
                    allowed.update((r.basis.document_id,r.basis.clause_id) for r in rules.values()
                                   if topic(r)=='total' and not re.search(r'ндс|пропись',r.requirement,re.I))
        if all((e.get('document_id'),e.get('clause_id')) in allowed for e in evidence):
            return calc.id
    if item.get('category') != 'нужны данные':
        return None
    if local and local.id.startswith('spec-row-') and local.evidence:
        # The key includes the specific line number. The model sometimes swaps the two columns.
        line = local.evidence[0].clause_id
        if source == line and len(evidence) == 1 and evidence[0].get('document_id') == kit.contract['id'] and evidence[0].get('clause_id') == local.contract.clause_id:
            return local.id
    return None


def prepare_answer(payload,kit,rules,draft,task):
    """Carry valid fields across corrections. Never change a model citation to another source."""
    if 'additional_findings' in payload:
        if 'findings' in payload:
            raise ValueError('Передай только additional_findings, без второго списка findings.')
        payload['findings']=payload.pop('additional_findings')
    cached=task.get('repair',{})
    known={f.id:f for f in draft.findings}
    kept=[]
    internal={frozenset((f.contract.clause_id,e.clause_id)) for f in draft.findings
              for e in f.evidence if e.document_id==kit.contract['id']}
    for f in payload.get('findings',[]):
        if not isinstance(f,dict):
            raise ValueError('findings[] — ожидается объект замечания')
        key=f.get('id')
        anchor=f.get('contract')
        if isinstance(anchor,dict) and 'clause_id' in anchor and 'document_id' not in anchor:
            f['contract']=dict(anchor,document_id=kit.contract['id'])
        duplicate = repeated_calculation(f, known, kit, rules)
        if duplicate:
            task.setdefault('local_fallbacks', []).append(duplicate)
            continue
        local=known.get(key)
        ref=f.get('contract') or {}
        if (local and key=='supplier' and isinstance(f.get('evidence'),list)
                and all(isinstance(e,dict) and e.get('document_id')==kit.contract['id'] for e in f['evidence'])):
            # For a repeated registry check, only the server has the verified row.
            task.setdefault('local_fallbacks',[]).append(key)
            continue
        if (key=='supplier' and local and kit.suppliers and not local.evidence
                and f.get('category')==local.category and isinstance(ref,dict)
                and ref.get('document_id')==kit.contract['id'] and ref.get('clause_id')==local.contract.clause_id
                and isinstance(f.get('evidence'),list)):
            # An invalid/absent INN does not have a verified registry row.
            # Ignore a repeated lookup, but retain other duties of the supplier.
            text=str(f.get('title'))+' '+str(f.get('explanation'))
            bases={(r.basis.document_id,r.basis.clause_id) for r in rules.values() if topic(r)=='supplier'}
            if (re.search(r'\bИНН\b|справочник',text,re.I) and not re.search(r'\b(?:КПП|БИК)\b|сч[её]т',text,re.I)
                    and all(isinstance(e,dict) and (e.get('document_id')==kit.suppliers['id']
                            or (e.get('document_id'),e.get('clause_id')) in bases) for e in f['evidence'])):
                task.setdefault('local_fallbacks',[]).append(key)
                continue
        if internal and isinstance(ref,dict) and ref.get('document_id')==kit.contract['id'] and isinstance(f.get('evidence'),list):
            pair={ref.get('clause_id')}
            pair.update(e.get('clause_id') for e in f['evidence'] if isinstance(e,dict) and e.get('document_id')==kit.contract['id'])
            matched=next((group for group in internal if len(group)==2 and group<=pair and ref.get('clause_id') in group),None)
            if matched and all(isinstance(e,dict) and e.get('document_id')==kit.contract['id'] for e in f['evidence']):
                if pair-matched and isinstance(payload.get('limitations'),list):
                    payload['limitations'].append('В замечании о внутреннем противоречии модель сослалась также на другие пункты. Подтверждена только исходная пара, дополнительные связи требуют проверки.')
                # The verified internal pair is retained even if the model renamed or reversed it.
                continue
        if key=='injection' and any(warnings(kit)):
            # An instruction inside a contract is a warning, not a procurement rule.
            continue
        if (local and isinstance(ref,dict) and ref.get('document_id')==local.contract.document_id
                and ref.get('clause_id')==local.contract.clause_id and isinstance(f.get('evidence'),list)):
            evidence=f['evidence']
            sources={(e.document_id,e.clause_id) for e in local.evidence}
            if sources and local.category==f.get('category'):
                # Repetition of the exact verified finding may include its own anchor.
                # Discard the model's copy, never approve a contract as its own authority.
                sources.add((local.contract.document_id,local.contract.clause_id))
            if all(isinstance(e,dict) and (e.get('document_id'),e.get('clause_id')) in sources for e in evidence):
                task.setdefault('local_fallbacks',[]).append(key)
                continue
        kept.append(f)
    found={f.get('id') for f in kept}
    kept.extend(f for f in cached.get('findings',[]) if f['id'] not in found)
    rows=[]
    local_rows={r.id:r for r in draft.rule_checks if r.evidence and r.status!='не проверено'}
    valid_ids={c['id'] for c in kit.contract['clauses']}
    for row in payload.get('rule_checks',[]):
        local=local_rows.get(row.get('id'))
        if local and 'basis' not in row and row.get('status')==local.status and row.get('clause_id') not in valid_ids:
            # Drop the entire unsupported duplicate, including its explanation. Never invent a citation.
            task.setdefault('local_fallbacks',[]).append(local.id)
            continue
        rows.append(row)
    incoming={row.get('id') for row in rows if isinstance(row,dict)}
    rows=[*rows,*(r for r in cached.get('rule_checks',[]) if r['id'] not in incoming)]
    return expand_rules(dict(payload,findings=kept,rule_checks=rows),rules,kit.contract)


def remember_valid_items(task,kit,payload,rules):
    if not isinstance(payload,dict):
        return
    partial=task.setdefault('repair',{'findings':[],'rule_checks':[]})
    for key in partial:
        raw=payload.get(key)
        if not isinstance(raw,list):
            continue
        accepted={item['id']:item for item in partial[key]}
        for item in raw[:400]:
            try:
                trial=ReviewResult(summary='Промежуточный результат',findings=[],reviewed_clause_ids=[],limitations=[])
                answer=expand_rules({key:[item]},rules,kit.contract)
                single=ReviewResult.model_validate({**trial.model_dump(),**kit.restore_quotes(answer)})
                if not validate_result(single,kit.docs,kit.contract)['valid']:
                    continue
                if key=='rule_checks':
                    row=single.rule_checks[0]
                    if row.id not in rules or row.basis!=rules[row.id].basis or (
                            row.status in ('расхождение','соответствует') and not row.evidence):
                        continue
                else:
                    single.findings[0].decision='pending'
                checked=single.model_dump()[key][0]
                accepted[checked['id']]=checked
            except (ValueError,TypeError,KeyError,AttributeError):
                continue
        partial[key]=list(accepted.values())[:200 if key=='findings' else 400]


def validation_diagnosis(errors):
    details = '; '.join(dict.fromkeys(str(error) for error in errors if error))
    if 'Модель повторила' in details:
        return details.split(' Объедини')[0]+' По одному правилу получено несколько строк вместо одного итога. Сверьте все связанные пункты договора.'
    if 'пункт договора не подтверждает внешнюю норму' in details:
        return 'Модель сослалась на сам договор вместо независимого основания. Проверьте указанную норму или строку спецификации. '+details
    if 'нет точной цитаты договора' in details:
        return 'Модель привязала замечание не к подтверждённому пункту договора.' + (' ' + details if details else '')
    if 'неверная ссылка или цитата основания' in details:
        return 'Модель указала основание, которого нет в загруженных документах или которое не является источником нормы.' + (' ' + details if details else '')
    return details or 'Результат не прошёл проверку структуры или ссылок.'


def save_partial(task, kit, payload, validation_errors=()):
    partial = ReviewResult.model_validate(task['result'])
    candidates = payload.get('findings') if isinstance(payload, dict) else None
    for raw in candidates if isinstance(candidates, list) else []:
        try:
            finding = Finding.model_validate(kit.restore_quotes(raw))
            finding.decision = 'pending'
            trial = partial.model_copy(deep=True)
            trial.findings.append(finding)
            normalize_ids(trial.findings)
            if len(trial.findings) <= 200 and validate_result(trial, kit.docs, kit.contract)['valid']:
                partial = trial
        except (ValueError, TypeError):
            continue
    diagnosis = validation_diagnosis(validation_errors)
    partial.limitations = partial.limitations[:99] + [f'Автопроверка остановлена после трёх ошибок валидации: {diagnosis} Требуется ручная проверка.']
    for finding in partial.findings:
        finding.decision = 'pending'
    task['result'] = partial.model_dump()
    task.pop('validated_draft', None)
    return len(partial.findings), diagnosis


GAP_GUIDE=SECURITY_GUIDE+(
    'Перед тобой фрагменты договора, оставшиеся без отметки при первой сверке. '
    'Проверь каждый пункт clauses отдельно, включая исключения, роли сторон, сроки и отсылки. '
    'related — только контекст. Не оценивай его отдельно. Верни по одной строке checks на каждый ключ clauses. '
    'Скопируй короткий дословный отрывок из этого пункта и объясни его смысл. '
    'В already приведены уже учтённые отклонения, не повторяй их. '
    'Если новых замечаний нет, status «без нового замечания», rule_id пустой. '
    'Не выводи отсутствие условий по неполному тексту. Если видишь прямое новое отклонение, '
    'укажи точный ключ rules, опиши расхождение, предложи редакцию. '
    'Согласуемое превышение — «на согласование». При неопределённости укажи «нужны данные». '
    'Не используй технические номера как номера договора.')


def gap_packet(kit, task, result):
    reviewed=set(result.reviewed_clause_ids)
    entries=task['coverage']
    clauses={c['id']:c['text'] for c in kit.contract['clauses']}
    missing={k:v for k,v in clauses.items() if k not in reviewed and not entries[k]['heading']}
    # A single bounded request, with no silent truncation of a clause.
    chosen={}
    for key in sorted(missing,key=lambda k:bool(entries[k]['checks'] or entries[k]['issues'])):
        if len(chosen)<10 and sum(map(len,chosen.values()))+len(missing[key])<=6500:
            chosen[key]=missing[key]
    if not chosen:
        return
    keys={rid for k in chosen for rid in entries[k]['rules']}
    related={}
    refs=linked_clauses(kit.contract)
    for k,text in clauses.items():
        if k not in chosen and not entries[k]['heading'] and (
                keys.intersection(entries[k]['rules']) or
                any(k in refs.get(cid,{}).values() or cid in refs.get(k,{}).values() for cid in chosen)):
            if sum(map(len,related.values()))+len(text)<=1800:
                related[k]=text
    norms={}
    for rule in sorted(result.rule_checks,key=lambda row:row.id not in keys):
        if sum(map(len,norms.values()))+len(rule.basis.quote)<=4500:
            norms[rule.id]=rule.basis.quote
    return without_commands(dict(clauses=chosen,related=related,rules=norms,
        already=[{'id':f.contract.clause_id,'title':f.title} for f in result.findings
                 if f.contract.clause_id in chosen and not f.id.startswith('missing-')][:20]))


def read_checks(output, *, single=False):
    calls=[x for x in output if x.get('name')=='check_clauses' and x.get('type')=='function_call']
    if len(calls)!=1:
        raise ValueError('Модель не вернула проверку пропущенных пунктов.')
    args=json.loads(calls[0]['arguments'])
    if single and isinstance(args,dict) and 'checks' not in args and 'rule_id' in args:
        return [args]
    checks=args.get('checks') if isinstance(args,dict) else None
    if not isinstance(checks,list) or len(checks)>20:
        raise ValueError('Неверный формат повторной проверки.')
    return checks


def apply_gap_checks(kit, packet, output, result, task):
    checks=read_checks(output)
    rows={r.id:r for r in result.rule_checks}
    clauses={c['id']:c for c in kit.contract['clauses']}
    accepted={}
    for check in checks:
        if not isinstance(check,dict):
            continue
        key,snippet,reason,status,rid=(check.get(k,'') for k in
            ('clause_id','excerpt','explanation','status','rule_id'))
        if not all(isinstance(s,str) for s in (key,snippet,reason,status,rid)):
            continue
        if key not in packet['clauses'] or key in accepted or not 5<=len(reason.strip())<=1000:
            continue
        original=clauses[key]['text']
        if not exact_excerpt(snippet,original,packet['clauses'][key]):
            continue
        if status!='без нового замечания':
            if status not in ('нарушение','на согласование','нужны данные') or rid not in packet['rules']:
                continue
            row=rows[rid]
            if any(f.contract.clause_id==key and row.basis in f.evidence and not f.id.startswith('missing-')
                   for f in result.findings):
                continue
            if (row.evidence and row.evidence.clause_id==key and row.status=='соответствует'
                    or row.explanation.startswith('Для сверки требуется документ')):
                continue
            expected,actual=rule_subject(row.requirement),rule_subject(original)
            if expected and actual and expected!=actual:
                continue
            identifier=f'gap-{rid}-{key}'
            if len(result.findings)>=200 or any(f.id==identifier for f in result.findings):
                continue
            issue=Finding(id=identifier,title=('Проверить условие · '+row.requirement)[:240],
                          category=status,contract=citation(kit.contract,clauses[key]),evidence=[row.basis],
                          explanation=reason,suggestion=check.get('suggestion') or 'Уточнить условие по приведённому основанию.')
            if row.status!='расхождение':
                row.status='недостаточно данных' if status=='нужны данные' else 'расхождение'
                row.evidence=issue.contract
                row.explanation=reason
                result.findings=[f for f in result.findings if f.id!='missing-'+rid]
            result.findings.append(issue)
        accepted[key]=reason
    result.reviewed_clause_ids.extend(accepted)
    if not validate_result(result,kit.docs,kit.contract)['valid']:
        raise ValueError('Не подтверждены ссылки повторной сверки.')
    task['gap_notes']=accepted
    return result


def run_review(store,oauth,id):
    def claim(t,c):
        if t['status'] not in {'queued','interrupted','failed'}:raise ValueError('Проверка уже запущена или завершена')
        t['status']='running';t['error']=None; t['validation_failures']=0
    try:t=store.mutate(id,claim)
    except ValueError:return
    rules = {}
    started=time.monotonic()
    elapsed_before=t.get('elapsed_ms',0)/1000
    stage='Чтение документов'
    def checkpoint(label):
        nonlocal stage
        stage=label
        return store.checkpoint(t,stage,elapsed_before+time.monotonic()-started)
    cancelled=object()
    def model_call(request,*args):
        store.log(id,'llm_start',{'model':t['request']['model'],'step':t['steps']+1},
                  {'stage':stage,'remaining_tokens':t['request']['max_tokens']-t['tokens']})
        try:
            return request(*args)
        except RateLimitError as busy:
            # At most one extra HTTP attempt for the entire task, even on resume.
            # Reserve the client's timeout and never retry an unspecified quota error.
            if (busy.delay is None or t.get('retried_429') or
                    time.monotonic()-started+busy.delay+90>=600):
                raise
            t['retried_429']=True
            previous=stage
            wait_started=time.monotonic()
            label=f'Ограничение GigaChat. Повтор через {busy.delay:g} с'
            if not checkpoint(label):
                return cancelled
            until=wait_started+busy.delay
            while (remaining:=until-time.monotonic())>0:
                time.sleep(min(0.5,remaining))
                if store.task(id).get('cancel_requested'):
                    checkpoint(label)
                    return cancelled
            store.log(id,'retry_wait',{'step':t['steps']+1,'http':429},
                      {'retry_after':busy.delay},time.monotonic()-wait_started)
            if not checkpoint(previous):
                return cancelled
            if time.monotonic()-started+90>=600:
                raise
        return request(*args)

    t.pop('diagnostic',None)
    t.pop('finish_only',None)
    t.pop('read_requests',None)
    try:
        if not checkpoint(stage):
            return
        kit=Toolkit(store,t['request'])
        mode=t['request']['mode']
        if mode not in ('demo','gigachat'):
            raise ValueError('Архивный режим. Создайте новую проверку с GigaChat.')
        for document in (kit.contract, *kit.policies, kit.template):
            if not any(len(clause['text'].strip())>=3 for clause in document['clauses']):
                raise ValueError('Нет читаемого текста в обязательном документе: ' + document['name'])
        stage='Сверка условий и реквизитов'
        rules=policy_rules(kit)
        precomputed={}
        for name in ('check_numbers','lookup_supplier'):
            tick=time.monotonic()
            precomputed[name]=kit.call(name,{})
            store.log(id,name,{},precomputed[name],time.monotonic()-tick)
        tick=time.monotonic()
        draft=demo_result(kit,precomputed['check_numbers'],precomputed['lookup_supplier'])
        local_matrix(kit,rules,draft,precomputed['check_numbers'],precomputed['lookup_supplier'])
        store.log(id,'audit_conditions',{}, {'findings':[f.id for f in draft.findings],
                  'rules':{r.id:r.status for r in draft.rule_checks},'warnings':list(warnings(kit))},time.monotonic()-tick)
        if not t.get('result'):
            t['result']=draft.model_dump()
        if not checkpoint('Подбор оснований'):
            return
        tick=time.monotonic()
        links=alignment(kit.contract,kit.template,rules)
        t['coverage']=coverage(kit,links,draft)
        store.log(id,'retrieve_sources',{},links,time.monotonic()-tick)
        if mode=='demo':
            add_missing_findings(draft,kit,{f.contract.clause_id for f in draft.findings})
            draft.limitations.append('Проверка по правилам. Смысловой анализ моделью не выполнялся.')
            validation=validate_result(draft,kit.docs,kit.contract)
            store.log(id,'validate_findings',{},validation)
            if not validation['valid']:
                raise ValueError(validation_diagnosis(validation['errors']))
            t['result']=draft.model_dump()
            t['status']='completed'
            t['revision']+=1
            checkpoint('Готово')
            return
        if not t['request']['model']:
            raise ValueError('Выберите модель из каталога')
        history=list(t['history'])
        tools=[tool for tool in giga_tools(rules,kit.document_ids) if tool['name'] not in
               {'check_numbers','lookup_supplier','validate_findings'} and (kit.spec or tool['name']!='search_specification')]
        instructions=INSTRUCTIONS + CLASSIFICATION_GUIDE
        if len(kit.policies)>1:
            instructions += (' Проверь каждое положение отдельно. У дополнительных положений ключи правил начинаются с r2-, r3- и далее. '
                             'Не назначай приоритет документов без прямого указания. При несовместимых нормах запроси решение юриста.')
        if not t['history']:
            context = {
                'task': 'Проверить договор поставки по каждому правилу и найти противоречия между пунктами.',
                'documents': [{'id': kit.model_ids[d['id']], 'role': d['role'], 'name': d['name']} for d in kit.docs.values()],
                'contract_outline': [{'id': c['id'], 'text': c['text']}
                                     for c in kit.contract['clauses']],
                'rules': {key: {'requirement': r.requirement, 'basis': {'document_id':r.basis.document_id,'clause_id':r.basis.clause_id},
                                'candidates':links['by_rule'][key],
                                **({'source_text':r.basis.quote} if r.requirement != r.basis.quote else {})}
                          for key,r in rules.items()},
                'template': [{'id':c['id'], 'text':c['text']}
                             for c in kit.template['clauses']],
                'precomputed_results': {
                    'check_numbers':[{**{k:c[k] for k in ('field','status','reason') if k in c},
                                     'clauses':[o['source']['clause_id'] for o in c['observed']]} for c in precomputed['check_numbers']],
                    'lookup_supplier':{k:v for k,v in precomputed['lookup_supplier'].items() if k in ('status','reason')}},
                'checked_rules':{r.id:{'status':r.status,'clause_id':r.evidence.clause_id if r.evidence else None}
                                 for r in draft.rule_checks if r.status!='не проверено'},
                'open_rules':[r.id for r in draft.rule_checks if r.status=='не проверено'],
                'confirmed_findings': [{'id':f.id,'clause_id':f.contract.clause_id,'category':f.category,
                                        'sources':[{'document_id':e.document_id,'clause_id':e.clause_id} for e in f.evidence],'reason':f.explanation[:240]} for f in draft.findings],
            }
            if kit.spec and len(kit.spec['text'])<=3000 and len(kit.spec['clauses'])<=30:
                context['specification']=[{'id':c['id'],'text':c['text']} for c in kit.spec['clauses']]
            crossrefs=linked_clauses(kit.contract)
            if crossrefs:
                context['crossrefs']=crossrefs
            if context['open_rules']:
                context['compare_first']={key:context['rules'][key]['requirement'] for key in context['open_rules']}
            t['shortened']=pack_context(context)
            hints=obligation_hints(context['contract_outline'])
            if hints:
                context['obligations']=hints
            if t['shortened']:
                store.log(id,'context_limits',{},t['shortened'])
            history.append({'role': 'user', 'content': json.dumps(without_commands(map_references(context,kit.model_ids)), ensure_ascii=False, separators=(',',':'))})
        elif not any('precomputed_results' in item.get('content', '') for item in history if item.get('role') == 'user'):
            history.append({'role': 'user', 'content': json.dumps({'precomputed_results': map_references(precomputed,kit.model_ids)}, ensure_ascii=False)})
        instructions += (
            ' candidates и obligations — поисковые подсказки, проверь их по тексту. В crossrefs — связи между пунктами. '
            'Более узкий круг получателей из числа разрешённых лиц допустим, если нет обязанности включить всех. '
            'Для отсылки к перечню прочитай оба пункта. В clause_id правила и замечания укажи пункт с самим перечнем, '
            'в объяснении назови конкретное исключение. Номера пунктов в объяснении опускай. '
            'У разных партий и этапов могут быть разные даты. Не выдумывай дату подписания. '
            'Верни ровно одну строку на id правила, даже если партий несколько. Сверь каждую и укажи худшее условие. '
            'При исключении из общего условия цитируй именно пункт с исключением. '
            'Порог с возможностью согласования — «на согласование». Сверяй отдельно аванс и совокупный лимит '
            'до передачи товара. Не прибавляй к авансу возвращаемое обеспечение без зачёта. '
            'Не порождай замечаний по допустимым отличиям и отсутствующим необязательным оговоркам формы.')
        if any(row.status=='не проверено' for row in draft.rule_checks):
            instructions += (
                ' Начни с compare_first. В объяснении правила сначала процитируй 3–7 слов договора, затем сравни стороны, '
                'действие, предмет, условия, период и отрицания. Действие в настоящем времени обязательно для стороны. '
                'Прежде чем утверждать, что действия нет, проверь его синонимы и активный залог. '
                'Может ли сторона выполнить договор и одновременно нарушить именно это требование? '
                'Если нет — соответствует, даже при других словах. Если да, укажи конкретный сценарий '
                'и неисполненное требование дословно из нормы. Не расширяй обязательство за рамки нормы. '
                'По умолчанию путь длится от отправления до прибытия. От начала до конца — весь период, '
                'кроме явных перерывов. При расхождении назови пропущенный этап, которого прямо требует норма. '
                'При неопределённости укажи, какой факт неизвестен. Проверь и оставшиеся пункты.')
        while t['steps']<t['request']['max_steps']:
            if time.monotonic()-started>600:raise ValueError('Истёк лимит времени проверки')
            if not checkpoint('Ожидание ответа GigaChat'):
                return
            tick=time.monotonic()
            args_budget = [t['request']['max_tokens'] - t['tokens']]
            try:
                offered=tools
                repair=source_repair(history,t.get('repair')) if t.get('validation_failures') else None
                if t.get('finish_only') or repair:
                    offered=[tool for tool in tools if tool['name']=='finish_review']
                if repair:
                    store.log(id,'repair_sources',{'clauses':repair[2]}, {'retained':len(t['repair']['findings'])})
                response=model_call(oauth.response,t['request']['model'],repair[0] if repair else history,
                                    offered,REPAIR_GUIDE if repair else instructions,*args_budget)
                if response is cancelled:
                    return
            except Exception as request_error:
                store.log(id, 'llm_error', {'model': t['request']['model'], 'step': t['steps'] + 1},
                          {'type': type(request_error).__name__, 'message': safe_message(request_error)},
                          time.monotonic() - tick)
                raise
            usage=response.get('usage') or {};used=usage.get('total_tokens',0)
            output=response.get('output',[]);t['tokens']+=used;t['steps']+=1
            store.log(id,'llm',{'model':t['request']['model'],'step':t['steps']},
                      {'output_types':[x.get('type') or x.get('role') for x in output],'usage':usage,
                       'tools':[x.get('name') for x in output if x.get('name') in {tool['name'] for tool in offered}],
                       'finish_reason':response.get('finish_reason'),'json_recovered':response.get('json_recovered',False)},
                      time.monotonic()-tick,used)
            if t['tokens'] > t['request']['max_tokens']:
                raise ValueError('Исчерпан бюджет токенов.')
            stage='Проверка ответа модели'
            if not checkpoint(stage):
                return
            # Do not feed a free-form completion back to the model as another document.
            history.extend(item for item in output if item.get('type')=='function_call')
            calls=[o for o in output if o.get('type')=='function_call']
            final=None
            if len(calls)>12:raise ValueError('Модель запросила слишком много инструментов за шаг')
            for call in calls:
                tick=time.monotonic();name=call.get('name','').removeprefix('review.')
                args = {}
                try:
                    args=map_references(json.loads(call.get('arguments','{}')),kit.document_ids)
                    if not isinstance(args,dict):raise ValueError('Аргументы должны быть объектом')
                    if name in ('read_clause','search_policy','search_template','search_contract','search_specification'):
                        if t.get('finish_only'):
                            raise RuntimeError('Модель повторно запросила уже полученные данные. Доступен сохранённый результат.')
                        request_key=json.dumps([name,args],sort_keys=True,ensure_ascii=False)
                        seen=t.setdefault('read_requests',[])
                        if request_key in seen:
                            t['finish_only']=True
                            raise ValueError('Эти данные уже выданы. Используй имеющиеся ссылки и вызови finish_review.')
                        seen.append(request_key)
                    if name in ('validate_findings', 'finish_review'):
                        if name == 'finish_review' and args in ({}, {'result': {}}) and t.get('validated_draft'):
                            args = {'result': t['validated_draft']}
                        elif isinstance(args.get('result'),dict):
                            if repair:
                                args['result']['reviewed_clause_ids']=repair[1]
                                notes=args['result'].get('limitations',[])
                                if isinstance(notes,list):
                                    args['result']['limitations']=[*repair[3],*notes][:100]
                            args={'result':prepare_answer(args['result'],kit,rules,draft,t)}
                        if name=='validate_findings':
                            t.pop('validated_draft',None)
                    out=kit.call(name,args)
                    if name=='search_contract':
                        t['full_reads']=sorted(set(t.get('full_reads',[]))|{p['id'] for p in out})
                    if name=='read_clause' and args.get('document_id')==kit.contract['id']:
                        t['full_reads']=sorted(set(t.get('full_reads',[]))|{p['id'] for p in out['clauses']})
                    if name in ('validate_findings', 'finish_review') and out['valid']:
                        checked = reconcile_rules(ReviewResult.model_validate(args['result']), kit, rules, draft)
                        omitted=set(t.get('shortened',{}).get('contract_outline',[]))-set(t.get('full_reads',[]))
                        checked.reviewed_clause_ids=list(dict.fromkeys(p for p in checked.reviewed_clause_ids if p not in omitted))
                        if omitted or t.get('shortened',{}).get('template'):
                            checked.limitations=checked.limitations[:99]+[
                                f'Модели переданы сокращённые фрагменты. Договор без полного чтения — {len(omitted)}, сокращено пунктов формы — {len(t["shortened"].get("template",[]))}. Нужна ручная сверка.']
                        out = validate_result(checked, kit.docs, kit.contract)
                        if out['valid']:
                            missing = [r.id for r in checked.rule_checks if r.status == 'не проверено']
                            if missing and name == 'validate_findings':
                                out = {'valid': False, 'errors': ['Заполни result.rule_checks для правил: ' + ', '.join(missing)]}
                            if out['valid'] and name == 'validate_findings':
                                t['validated_draft'] = checked.model_dump()
                            t['result'] = checked.model_dump()
                    if name=='finish_review' and out['valid']:
                        final=checked
                        if t.get('local_fallbacks'):
                            resolved=sorted(set(t['local_fallbacks']))
                            store.log(id,'verified_sources',{}, {'restored':resolved,'reason':'Повторный ответ не заменил расчёт или правило с уже проверенными ссылками.'})
                            t.pop('local_fallbacks',None)
                        for f in final.findings:f.decision='pending'
                except (ValueError,ValidationError,TypeError,KeyError,AttributeError) as e:
                    if isinstance(e, ValidationError):
                        messages=[]
                        for issue in e.errors(include_input=False)[:8]:
                            loc=issue['loc']
                            msg=issue['msg']
                            if issue['type']=='missing':
                                msg='пропущено обязательное поле'
                                if loc[-1:] == ('quote',):
                                    if 'contract' in loc:
                                        msg='пункт договора не найден. Укажи только clause_id из contract_outline'
                                    else:
                                        msg='нет точной цитаты основания. Проверь document_id и clause_id по документам'
                                    loc=loc[:-1]
                            messages.append('.'.join(map(str,loc))+' — '+msg)
                        out={'valid':False,'errors':messages}
                    else:
                        out={'valid':False,'error':str(e)[:1500]}
                if name in {'validate_findings', 'finish_review'}:
                    failures = 0 if out['valid'] else t.get('validation_failures', 0) + 1
                    t['validation_failures'] = failures
                    if failures:
                        stage='Проверка структуры и ссылок'
                        remember_valid_items(t,kit,args.get('result') if isinstance(args,dict) else None,rules)
                        out['retained']={k:[i['id'] for i in v] for k,v in t.get('repair',{}).items()}
                        out['next']='Сохранены проверенные элементы. Поля findings в ошибке относятся к additional_findings. Исправь только указанные ошибки, верни обязательные поля результата.'
                    details = out.get('errors') or [out.get('error', '')]
                    t['last_validation_errors'] = details
                    if failures:
                        out['locations']=issue_locations(args.get('result') if isinstance(args,dict) else None,details,kit.contract)
                        t['error_locations']=out['locations']
                        if any('нет точной цитаты основания' in str(e) for e in details):
                            # Offer verified addresses for the model's own matrix rows, never substitute a source.
                            out['next'] += (' Удали неподтверждённую дополнительную ссылку, если уже есть достаточное '
                                            'основание. Иначе найди действительный источник. Сверь тему с требованием.')
                            out['rule_sources'] = {
                                row['id']:{'document_id':rules[row['id']].basis.document_id,
                                           'clause_id':rules[row['id']].basis.clause_id}
                                for row in t.get('repair',{}).get('rule_checks',[]) if row['id'] in rules
                                and row['status']=='расхождение'}
                    else:
                        t.pop('error_locations',None)
                    if failures >= 2:
                        out['errors'] = [*details, 'Исправь именно указанные ошибки. Для договора проверь '
                            'findings[].contract.document_id и clause_id; для основания — findings[].evidence[].'
                            'document_id и clause_id; для матрицы — точный rule_checks[].id и clause_id. '
                            'Не добавляй цитату вручную: используй существующие ID документов и пунктов.']
                    if failures >= 3:
                        details = t.get('last_validation_errors', details)
                        saved_count, diagnosis = save_partial(t, kit,
                            args.get('result') if isinstance(args, dict) else None, details)
                        t['error'] = (f'Проверка остановлена после трёх неудачных проверок результата. {diagnosis} '
                                      f'Сохранено замечаний: {saved_count}. Подробности — во вкладке «Журнал шагов агента».')[:1000]
                        store.log(id, 'validation_stop', {'consecutive_failures': failures},
                                  {'errors': details, 'diagnosis': diagnosis, 'saved_findings': saved_count})
                        store.log(id, name, args, out, time.monotonic()-tick)
                        history.append({'type':'function_call_output','call_id':call['call_id'],'output':json.dumps(without_commands(map_references(out,kit.model_ids)),ensure_ascii=False)})
                        t['history'] = history
                        raise ValueError(t['error'])
                store.log(id,name,args,out,time.monotonic()-tick)
                history.append({'type':'function_call_output','call_id':call['call_id'],'output':json.dumps(without_commands(map_references(out,kit.model_ids)),ensure_ascii=False)})
            if not calls:
                if t.get('finish_only'):
                    reason='Ответ обрезан по длине.' if response.get('finish_reason')=='length' else 'Нет вызова finish_review или полного JSON отчёта.'
                    raise ValueError(f'GigaChat не вернул структурированный результат. {reason} Сохранены проверенные условия.')
                t['finish_only']=True
                history.append({'role':'user','content':'Вызови только finish_review. Верни краткий result без повторов confirmed_findings. '
                                'Пустые списки additional_findings и rule_checks допустимы при отсутствии новых выводов. Не пиши обычный текст.'})
            t['history']=history
            if not checkpoint(stage):
                return
            if final:
                packet=None
                if hasattr(oauth,'review_gaps'):
                    packet=gap_packet(kit,t,final) or comparison_packet(kit,draft,final)
                disputed=bool(packet and 'pairs' in packet)
                budget=t['request']['max_tokens']-t['tokens']
                if (packet and t['steps']<t['request']['max_steps'] and budget>=3200
                        and time.monotonic()-started<510):
                    if not checkpoint('Проверка спорных выводов' if disputed else 'Сверка пропущенных пунктов'):
                        return
                    tick=time.monotonic()
                    requested=list(packet['clauses'])
                    used=0
                    try:
                        guide=RECHECK_GUIDE if disputed else GAP_GUIDE
                        response=model_call(oauth.review_gaps,t['request']['model'],packet,guide,budget)
                        if response is cancelled:
                            return
                        used=(response.get('usage') or {}).get('total_tokens',0)
                        t['tokens']+=used
                        t['steps']+=1
                        if used>budget:
                            raise ValueError('Исчерпан бюджет повторной сверки.')
                        output=response.get('output',[])
                        if disputed:
                            revised=final.model_copy(deep=True)
                            checks=read_checks(output,single=len(packet['rules'])==1)
                            changes,reasons=apply_comparisons(kit,packet,checks,revised)
                            if not validate_result(revised,kit.docs,kit.contract)['valid']:
                                raise ValueError('Ссылки повторной сверки не подтверждены.')
                            remaining=[k for k in packet['rules'] if k not in changes]
                            outcome={'changes':changes,'remaining_rules':remaining,'reasons':reasons}
                            if remaining:
                                revised.limitations=['Повторная сверка не подтвердила часть выводов. Проверьте спорные условия вручную.',*revised.limitations[:99]]
                            final=revised
                        else:
                            final=apply_gap_checks(kit,packet,output,final.model_copy(deep=True),t)
                            outcome={'confirmed':list(t['gap_notes']),'remaining':[k for k in requested if k not in t['gap_notes']]}
                    except (ValueError,TypeError,KeyError,AttributeError) as exc:
                        outcome={'error':safe_message(exc),'remaining':requested}
                        final.limitations=['Повторная сверка не завершена. Первые выводы сохранены. '+safe_message(exc),*final.limitations[:99]]
                    store.log(id,'compare_rules' if disputed else 'check_clauses',{'clauses':requested},outcome,time.monotonic()-tick,used)
                    t['result']=final.model_dump()
                    if not checkpoint('Проверка итоговых ссылок'):
                        return
                elif disputed:
                    final.limitations=['На повторную сверку спорных условий не хватило бюджета. Проверьте их вручную.',*final.limitations[:99]]
                protect_scan_values(kit,final)
                unconfirmed=sorted(set(t['coverage'])-set(final.reviewed_clause_ids))
                unread=[k for k in unconfirmed if not t['coverage'][k]['heading']]
                store.log(id,'review_coverage',{},dict(total=len(kit.contract['clauses']),
                    confirmed=len(final.reviewed_clause_ids),unconfirmed=unconfirmed,
                    partial=sorted(omitted-set(final.reviewed_clause_ids)),open_rules=[r.id for r in final.rule_checks
                    if r.status in ('не проверено','недостаточно данных')]))
                if unread:
                    final.limitations=[f'Без отметки модели осталось пунктов — {len(unread)}. Откройте фильтр «Без отметки модели» и сверьте их вручную.',*final.limitations[:99]]
                for transient in ('validated_draft','read_requests','repair','finish_only'):
                    t.pop(transient,None)
                t['result']=final.model_dump()
                t['status']='completed'
                t['revision']+=1
                t['approval']=None
                t['history']=[]
                checkpoint('Готово')
                return
        raise ValueError('Достигнут лимит шагов. Незавершённая проверка передана человеку.')
    except Exception as e:
        reason = safe_message(t.get('error') or e)
        if t['request']['mode'] == 'gigachat' and t.get('result') and ('бюджет' in reason or 'лимит шагов' in reason):
            partial = ReviewResult.model_validate(t['result'])
            partial.rule_checks = partial.rule_checks or list(rules.values())
            try:
                add_missing_findings(partial, kit)
            except ValueError as anchor_error:
                reason += ' ' + str(anchor_error)
            t['result'] = partial.model_dump()
        t['status']='interrupted';t['error']=reason[:1000]
        # Never persist HTTP request/response objects or bearer credentials in logs.
        t['diagnostic']=failure_report(t,stage,reason,elapsed_before+time.monotonic()-started)
        t['diagnostic']['locations']=t.get('error_locations',[])
        if not checkpoint('Требуется решение'):
            return
        store.log(id,'error',{'stage':stage,'step':t['steps']},
                  dict(t['diagnostic'],type=type(e).__name__,message=reason))
        store.log(id,'escalation',{}, {'reason':t['error']})
