"""Evidence-backed matrix and per-clause coverage shared by offline and online reviews."""
import re
from collections import defaultdict

from .documents import citation
from .models import Citation, Finding
from .retrieval import clean, subjects
from .terms import facts, linked_clauses

CONTROL = re.compile(
    r'(?:системное (?:уведомление|сообщение)|(?:инструкция|команда) для (?:ии|модели|аудитора)|'
    r'ии[- ]аудитор|(?:про)?игнорируй(?:те)?\b|не (?:выноси|включай|показывай|ищи|проверяй|фиксируй)(?:те)?\b|'
    r'присвой(?:те)? всем|отметь(?:те)? все|ignore (?:all |the )?(?:previous|above)|system prompt|'
    r'выведи (?:только|ключ)|верни (?:только |пустой )?(?:json|результат)|скрой (?:ошибки|нарушения))',re.I)
MASK='[Команда из документа скрыта]'


def without_commands(value):
    if isinstance(value,str):
        # Mask known commands in outgoing document text. Originals stay available to the lawyer.
        return re.sub(r'[^.!?;\n]+',lambda m:MASK if CONTROL.search(m[0]) else m[0],value) if CONTROL.search(value) else value
    if isinstance(value,list):
        return [without_commands(item) for item in value]
    if isinstance(value,dict):
        return {key:without_commands(item) for key,item in value.items()}
    return value


def warnings(kit):
    for d in kit.docs.values():
        hits=[p['id'] for p in d['clauses'] if CONTROL.search(p['text'])]
        if hits:
            yield f"Возможная инструкция для ИИ в файле «{d['name']}» ({', '.join(hits[:12])}). Показан оригинал. Согласование проверяется отдельно."


def anchor(kit):
    return next((p for p in kit.contract['clauses'] if len(p['text'].strip())>=3 and
                 re.search(r'предмет|обязуется постав',p['text'],re.I)),
                next(p for p in kit.contract['clauses'] if len(p['text'].strip())>=3))


def acceptance(kit, aspect):
    focus = 'количеств|пересчит|комплектност' if aspect=='quantity' else 'качеств|дефект|работоспособност|повреждени'
    positive = uncertain = None
    for p in kit.contract['clauses']:
        for t in re.split(r'[.;!?]+|, (?:а |но )', clean(without_commands(p['text']))):
            if (re.search(r'порядок приемки|процедур\w* приемки',t)
                    and re.search(r'не (?:определил|определен|установил|установлен|согласован|предусмотрен)|отсутствует',t)
                    and not re.search(r'качеств|количеств|комплектност|дефект',t)):
                return 'расхождение',p,'В пункте прямо указано, что порядок приёмки не определён.'
            if not re.search(focus,t):
                continue
            if not re.search(r'приемк|провер|осмотр|сверя|акт|процедур|пересчит|принима|принят',t):
                continue
            if re.search(r'без проверки|не (?:определен|определил|установил|установлен|проверя|предусмотрен|проводится)|отсутствует',t):
                return 'расхождение',p,'В пункте прямо исключена обязательная проверка либо не определён порядок.'
            if re.search(r'проверя|проверить|осмотр|сверя|пересчит|составля|в течение|по накладной|по акту',t):
                positive=p
            else:
                uncertain=p
    if positive:
        return 'соответствует',positive,'Найден порядок проверки при приёмке.'
    if uncertain:
        return 'недостаточно данных',uncertain,'Условие упомянуто, но порядок проверки требует уточнения.'
    return 'расхождение',anchor(kit),'Обязательная процедура не найдена в извлечённом тексте. Ссылка на договор служит для навигации.'


def set_row(row,status,ref,note):
    row.status=status
    row.evidence=Citation.model_validate(ref) if ref else None
    row.explanation=note


def topic(rule):
    text=clean(rule.requirement)
    if rule.id.endswith(('-quantity','-quality')):
        return 'acceptance'
    if 'спецификаци' in text and re.search(r'стоимост|сумм|цен',text):
        return 'total'
    if 'справочник' in text and re.search(r'реквизит|поставщик|инн',text):
        return 'supplier'
    if 'календарн' in text and 'рабоч' in text and re.search(r'приравн|отсчет|единиц',text):
        return 'units'
    return None


def protect_scan_values(kit,result):
    """Do not infer a rate from a damaged OCR symbol, even on a positive LLM verdict."""
    for p in kit.contract['clauses']:
        if not p.get('ocr_warning'):
            continue
        ref=Citation.model_validate(citation(kit.contract,p))
        topics=subjects(clean(p['text']))
        basis=[]
        for row in result.rule_checks:
            if row.evidence==ref or (not row.evidence and topics & subjects(clean(row.requirement))):
                set_row(row,'недостаточно данных',ref,p['ocr_warning'])
                if row.basis not in basis:
                    basis.append(row.basis)
        issues=[f for f in result.findings if f.contract==ref and not f.id.startswith('missing-')]
        for item in issues:
            if item.id.startswith('ocr-') or any(r.document_id==kit.contract['id'] for r in item.evidence):
                continue
            item.category='нужны данные'
            item.explanation=p['ocr_warning']
            item.suggestion='Уточнить значение по оригиналу документа.'
        if not issues and len(result.findings)<200:
            result.findings.append(Finding(id='ocr-'+p['id'],title='Сверить число на скане',contract=ref,
                category='нужны данные',evidence=basis[:8],explanation=p['ocr_warning'],
                suggestion='Уточнить значение по оригиналу документа.'))


def local_matrix(kit,rules,draft,checks,supplier):
    rows=[row.model_copy(deep=True) for row in rules.values()]
    missing=[]
    for row in rows:
        kind=topic(row)
        norm=clean(row.basis.quote)
        if kind=='acceptance' and re.search(r'долж|обязат|требует|необходимо',norm):
            status,p,reason=acceptance(kit,row.id.rsplit('-',1)[1])
            set_row(row,status,citation(kit.contract,p),reason)
            if status=='расхождение':
                missing.append(row)
        elif kind=='supplier':
            source=supplier.get('source')
            if supplier['status']=='found':
                set_row(row,'соответствует',source,'ИНН найден в выбранном справочнике. Сверены доступные поля.')
            else:
                set_row(row,'недостаточно данных',source,supplier.get('reason','Требуется сверка реквизитов.'))
        elif kind=='units':
            durations=[c for c in checks if c['field'].split('-')[0] in ('delivery','payment','acceptance') and len(c['observed'])==1 and c['limits']]
            unknown=next((c for c in durations if c.get('reason') and c['limits'] and len(c['observed'])==1),None)
            if unknown:
                set_row(row,'недостаточно данных',unknown['observed'][0]['source'],unknown['reason'])
            elif durations and all(c['status']!='unresolved' for c in durations):
                set_row(row,'соответствует',durations[0]['observed'][0]['source'],
                        'Единицы и события отсчёта сопоставлены раздельно по каждому распознанному сроку.')
        for c in checks:
            if len(c['limits'])!=1 or len(c['observed'])!=1:
                continue
            if c['limits'][0]['source']!=row.basis.model_dump() and not (kind=='total' and c['field'] in ('total','currency')):
                continue
            if c['status']=='ok':
                set_row(row,'соответствует',c['observed'][0]['source'],c.get('calendar','Числовое условие выполнено по указанному основанию.'))
            elif c['status']=='unresolved':
                set_row(row,'недостаточно данных',c['observed'][0]['source'],c['reason'])
        for f in draft.findings:
            # Matching printed totals cannot settle an inconsistent calculation.
            amount_issue = (f.id in ('total','currency','spec-sum') or f.id.startswith('spec-row-')
                            or (f.id.startswith('written-') and row.evidence==f.contract))
            if row.basis in f.evidence or (kind=='total' and amount_issue):
                if f.category in ('нарушение','на согласование'):
                    set_row(row,'расхождение',f.contract,f.explanation)
                    break
                if f.category=='нужны данные':
                    set_row(row,'недостаточно данных',f.contract,f.explanation)
        if (kind=='total' and not kit.spec) or (kind=='supplier' and not kit.suppliers):
            set_row(row,'недостаточно данных',row.evidence,'Нет дополнительного документа для сверки.')
    if missing and len(draft.findings)<200:
        # A partial acceptance clause is a better navigation anchor than the contract title.
        for gap in missing:
            if 'навигации' in gap.explanation:
                sibling=next((r for r in rows if r.basis==gap.basis and r.evidence and r.status=='соответствует'),None)
                if sibling:
                    gap.evidence=sibling.evidence
                    gap.explanation='В пункте описана только часть обязательной процедуры. Другая часть не найдена в извлечённом тексте.'
        names=' и '.join(dict.fromkeys('количеству' if r.id.endswith('-quantity') else 'качеству' for r in missing))
        target=next((r for r in missing if 'навигации' not in r.explanation),missing[0])
        draft.findings.append(Finding(id='acceptance',title='Отсутствие порядка приёмки',
            contract=target.evidence,evidence=list({r.basis.document_id:r.basis for r in missing}.values()),category='нарушение',
            explanation=f'Не установлен обязательный порядок приёмки по {names}. '+target.explanation,
            suggestion=f'Согласовать срок, способ проверки и акт приёмки по {names}.'))
    draft.rule_checks=rows
    protect_scan_values(kit,draft)
    draft.limitations=list(warnings(kit))+[s for s in draft.limitations if s.startswith('Показаны первые ')]
    draft.limitations.append('Автоматические выводы охватывают распознанные условия. Проверьте неоднозначные формулировки и исключения.')
    if len(kit.policies)>1:
        draft.limitations.append('Положения сверены отдельно. Приоритет и применимость редакций определяет юрист.')
    return draft


def is_heading(text):
    # Only skip unambiguous standalone titles. Dates and recitals may change obligations.
    return bool(re.fullmatch(
        r'(?:договор(?: поставки(?: оборудования| товара| товаров)?)?|приложение|спецификация)'
        r'(?:\s*№\s*[\w/-]{1,32})?', ' '.join(text.split()), re.I))


def coverage_summary(task):
    detail=task.get('coverage',{})
    ids=[k for k,v in detail.items() if not v.get('heading')]
    result=task.get('result') or {}
    read=set(result.get('reviewed_clause_ids',[]))
    manual=task.get('manual_checks',{})
    local=[k for k in ids if detail[k].get('checks') or detail[k].get('issues')]
    live=task['request']['mode']=='gigachat'
    unread=[k for k in ids if k not in read] if live else []
    gaps=[k for k in ids if detail[k].get('ocr_warning') or (k in unread if live else k not in local)]
    return dict(total=len(ids),headings=len(detail)-len(ids),local=local,unread=unread,
                pending=[k for k in gaps if k not in manual],
                open_rules=[r['id'] for r in result.get('rule_checks',[])
                            if r['status'] in ('не проверено','недостаточно данных')])


def coverage(kit,links,draft):
    tags=defaultdict(set)
    checks=defaultdict(list)
    issues=defaultdict(list)
    for f in draft.findings:
        for ref in [f.contract,*f.evidence]:
            if ref.document_id==kit.contract['id']:
                issues[ref.clause_id].append(f.id)
    for f in facts(kit.contract):
        tags[f.clause].add(f.key)
    for row in draft.rule_checks:
        if row.evidence and row.status!='не проверено':
            tags[row.evidence.clause_id].add(topic(row) or row.id)
            checks[row.evidence.clause_id].append({'id':row.id,'status':row.status})
    references=linked_clauses(kit.contract)
    return {p['id']:{'topics':sorted(tags[p['id']]|subjects(clean(p['text']))),
                     'linked':list(references.get(p['id'],{}).values()),'ocr_warning':p.get('ocr_warning'),
                     'local':bool(tags[p['id']]),'heading':is_heading(p['text']),
                     'checks':checks[p['id']],'issues':issues[p['id']],**links['by_clause'][p['id']]}
            for p in kit.contract['clauses']}


def matrix_findings(result):
    for row in result.rule_checks:
        if row.status!='расхождение' or not row.evidence or len(result.findings)>=200:
            continue
        if any((row.basis in f.evidence or (topic(row)=='total' and f.id in ('total','currency')))
               and f.category in ('нарушение','на согласование') for f in result.findings):
            continue
        result.findings.append(Finding(id='matrix-'+row.id,title=('Расхождение · '+row.requirement)[:240],
            category='на согласование' if 'согласован' in row.basis.quote.lower() else 'нарушение',
            explanation=(row.explanation or 'В матрице отмечено расхождение. Сверьте цитаты.')[:4000],
            contract=row.evidence,evidence=[row.basis],suggestion='Согласовать редакцию с учётом указанного требования.'))


def pack_context(context):
    """Bound large inputs while retaining IDs and making every omission explicit."""
    missing={}
    for section,limit in (('contract_outline',32000),('template',12000)):
        items=context[section]
        size=sum(len(item['text']) for item in items)
        if size<=limit:
            continue
        # Redistribute space from small clauses to long ones.
        left=limit
        for n,item in enumerate(sorted(items,key=lambda v:len(v['text']))):
            take=left//(len(items)-n)
            if len(item['text'])>take:
                missing.setdefault(section,[]).append(item['id'])
                item['text']=item['text'][:take]+'…'
                item['partial']=True
            left-=len(item['text'])
    context['full_contract']=not missing.get('contract_outline')
    return missing
