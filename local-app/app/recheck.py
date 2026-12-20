"""Resolve ambiguous model-only comparisons against a bounded set of exact clauses."""
from collections import Counter
import json
import re

from .audit import without_commands
from .documents import citation
from .models import Citation, Finding
from .rule_checks import SECURITY_GUIDE
from .terms import linked_clauses


RECHECK_GUIDE=SECURITY_GUIDE+(
    ' Независимо сравни каждое требование rules только с указанными для него пунктами pairs. '
    'Для каждого rule_id дай ровно один вывод. Ключ pN берётся из pairs, не из печатного номера. '
    'Если разрешён доступ только сотрудникам, ограничить его частью сотрудников допустимо. Перечитай связанные пункты вместе. '
    'В clause_id укажи только ключ из pairs для этого правила. В excerpt цитируй именно этот пункт. '
    'Остальные пункты — контекст. Сверяй состав перечня и исключения, а не только общее условие. '
    'При условном исключении выбери именно исключение, даже если общий пункт соответствует. '
    'Доступ к реестру или списку проверяй по фактическим получателям, включая сторонние организации. '
    'Не считай прямой запрет согласуемым без явной оговорки о согласовании. '
    'В excerpt скопируй точные 3–7 слов этого условия. Объясни разрешённое действие и круг лиц. '
    'Если можно исполнить договор и нарушить прямую норму, укажи этот сценарий и статус «нарушение» '
    'или «на согласование» при явно разрешённом согласовании. Иначе статус «соответствует». '
    'Сопоставь роли в сделке, а не названия сторон. Если должник делает работу штатными силами, '
    'учти это при проверке запрета привлечь третьих лиц. Перефразирование допустимо. Если правило '
    'запрещает действие и исполнение точного условия договора уже исключает его, запрет соблюдён. '
    'Сверяй границы периодов по тексту. Условие после события само по себе не нарушает норму '
    'о периоде до события. Не предполагай разрыв между событием и оформлением акта без указания '
    'на разные даты или порядок. Если разрыв указан, найди, кто несёт расходы в этом промежутке. '
    'Не добавляй требований к форме слов или документов, которых нет в норме. '
    'Не выводи отсутствие условия во всём договоре из неполного текста. Если решение невозможно, '
    'укажи «нужны данные» и недостающий факт. Номера пунктов не придумывай.')


def list_reference(key,target,texts):
    return (target and re.search(r'\b(?:из|по|в|согласно)\s+(?:п(?:ункт[ауе]?|\.)|§)\s*\d+(?:\.\d+)*[.]?$',texts[key],re.I)
                and re.search(r'относятся|включены|входят|являются|исчерпывается|состоят из|[—:]',texts[target],re.I))


def conditional_sources(source,texts,requirement):
    # A default cannot demonstrate that a stricter rule holds in every case.
    # Require the actual exception, with vocabulary shared by the same duty.
    def stems(text):
        return {word[:5] for word in re.findall(r'[а-яё]{5,}',text.lower().replace('ё','е'))
                if word[:5] not in {'покуп','поста','заказ','прода','сторо','догов','товар','обычн'}}
    subject=stems(source.quote)|stems(requirement)
    return [key for key,text in texts.items() if key!=source.clause_id
            and re.search(r'\b(?:если|в случае|кроме|за исключением|при условии|на период|однако|когда)\b',text,re.I)
            and subject & stems(text)]


def comparison_packet(kit,draft,result):
    """Only revisit one-to-one findings. Local checks and multi-source issues are protected."""
    verified={row.id for row in draft.rule_checks if row.status!='не проверено'}
    protected={f.id for f in draft.findings}
    links=linked_clauses(kit.contract)
    texts={c['id']:c['text'] for c in kit.contract['clauses']}
    rules,pairs,clauses={},{},{}
    for row in result.rule_checks:
        if row.id in verified or len(rules)>=4:
            continue
        issues=[f for f in result.findings if row.basis in f.evidence and not f.id.startswith('missing-')]
        if len(issues)>1:
            continue
        issue=issues[0] if issues else None
        if issue and (issue.id in protected or len(issue.evidence)!=1 or issue.category=='допустимо'):
            continue
        source=issue.contract if issue else row.evidence
        # For short contracts, a missing anchor or a conditional exception
        # warrants a second reading of the complete text, not just the first hit.
        unresolved=not issue and row.status in ('не проверено','недостаточно данных')
        exception=issue and re.search(r'\b(?:обычно|как правило|по общему правилу|во всех случаях)\b',
                                      source.quote,re.I)
        period=issue and re.search(r'не охватыва\w* (?:весь )?период|неопредел[её]нность периода|разрыв между',
                                   issue.explanation,re.I)
        if (unresolved or exception or period) and 0<len(texts)<=18 and max(map(len,texts.values()))<=3000:
            candidates=conditional_sources(source,texts,row.requirement) if exception else list(texts)
            # Keep pointers in context, but do not cite them as proof of membership.
            candidates=[key for key in candidates if not (len(links.get(key,{}))==1 and
                        list_reference(key,next(iter(links[key].values())),texts))]
            if not candidates:
                continue
            if sum(map(len,texts.values()))+sum(map(len,rules.values()))+len(row.requirement)<=6500:
                clauses=texts.copy()
                rules[row.id]=row.requirement
                pairs[row.id]=candidates
                continue
        if not source or source.document_id!=kit.contract['id']:
            continue
        key=source.clause_id
        if not issue and (row.status!='соответствует' or not links.get(key)):
            continue
        relevant=list(dict.fromkeys([key,*links.get(key,{}).values()]))
        if len(relevant)>3 or (row.evidence and row.evidence.clause_id not in relevant):
            continue
        if len(relevant)==1 and issue and not re.search(
                r'по смыслу|соответствует (?:норме|требован)|эквивалент|формальн|дословн|'
                r'не (?:закреплен|предусмотрен|указан|описан|установлен|содержит|запреща)|отсутств|'
                r'(?:норма|положение|правило) требует',
                issue.title+' '+issue.explanation,re.I):
            continue
        if key not in texts or any(len(texts[cid])>3000 for cid in relevant):
            continue
        bundle={**clauses,**{cid:texts[cid] for cid in relevant}}
        if sum(map(len,bundle.values()))+sum(map(len,rules.values()))+len(row.requirement)>6500:
            continue
        # A bare reference to a list contains no actual list members. Keep
        # the referring sentence as context, but ask for proof from the list.
        target=relevant[1] if len(relevant)==2 else None
        if list_reference(key,target,texts):
            relevant=[target]
        elif not issue:
            continue
        clauses=bundle
        rules[row.id]=row.requirement
        pairs[row.id]=relevant
    if rules:
        return without_commands(dict(rules=rules,clauses=clauses,pairs=pairs))


def narrower_staff(rule,clause,reason):
    # Only an explicit subset, same party, no extra recipients or universal right.
    if not re.search(r'уже,? чем|не охватыва\w* всех|не все[хм]? (?:сотрудник|работник)|сужа\w* круг',reason,re.I):
        return False
    if re.search(r'\bне\b|[,;:]|согласован|разрешени|дополнител|все[хм]?|кажд\w*|любо\w*|не только|кроме|исключени|запрещ|нельзя|обязан|не вправе',rule,re.I):
        return False
    limit=re.search(r'\b(?:только|исключительно) (?:работник|сотрудник)\w* (покупателя|заказчика|поставщика|продавца)\.?$',rule,re.I)
    if not limit:
        return False
    return bool(re.fullmatch(r'(?:\d+(?:\.\d+)*[.)] )?(?:в (?:перечень|список) входят (?:только |исключительно )|'
                             r'перечень (?:лиц|получателей) исчерпывается )штатн\w* [а-яё-]+ '+limit[1]+r'\.?',
                             clause.strip(),re.I))


def apply_comparisons(kit,packet,checks,result):
    count=Counter(x['rule_id'] for x in checks if isinstance(x,dict) and isinstance(x.get('rule_id'),str))
    rows={r.id:r for r in result.rule_checks}
    clauses={p['id']:p for p in kit.contract['clauses']}
    confirmed={}
    rejected={key:'Нет ответа по правилу' for key in packet['rules']}
    for check in checks:
        if not isinstance(check,dict):
            continue
        rid,key,snippet,reason,status,proposal=(check.get(k,'') for k in
            ('rule_id','clause_id','excerpt','explanation','status','suggestion'))
        if not all(isinstance(s,str) for s in (rid,key,snippet,reason,status,proposal)):
            continue
        if rid not in packet['pairs']:
            continue
        if count[rid]!=1:
            rejected[rid]=f'По одному требованию получено несколько выводов ({count[rid]})'
            continue
        if key not in packet['pairs'][rid]:
            rejected[rid]='Указан пункт вне предложенного списка источников'
            continue
        if not 8<=len(reason.strip())<=1000:
            rejected[rid]='Объяснение должно содержать от 8 до 1000 символов'
            continue
        if not exact_excerpt(snippet,clauses[key]['text'],packet['clauses'][key]):
            rejected[rid]='Отрывок не совпадает с исходным пунктом'
            continue
        row=rows[rid]
        issue=next((f for f in result.findings if row.basis in f.evidence and not f.id.startswith('missing-')),None)
        if status not in ('соответствует','нарушение','на согласование'):
            rejected[rid]='Модель не смогла сопоставить условия однозначно'
            continue
        model_status=status
        if (status!='соответствует' and narrower_staff(row.requirement,clauses[key]['text'],reason)
                and any(key in refs.values() for refs in linked_clauses(kit.contract).values())):
            status='соответствует'
            reason='Перечень ограничен штатными сотрудниками указанной стороны. Норма исключает посторонних, но не требует наделить этим правом весь штат.'
        if not issue and status!='соответствует' and len(result.findings)>=200:
            rejected[rid]='Достигнут лимит замечаний'
            continue
        rejected.pop(rid,None)
        confirmed[rid]={'previous':issue.contract.clause_id if issue else getattr(row.evidence,'clause_id',None),'clause_id':key,
                        'previous_category':issue.category if issue else row.status,'status':status}
        if model_status!=status:
            confirmed[rid].update(model_status=model_status,correction='Ограничение круга сотрудников')
        row.evidence=Citation.model_validate(citation(kit.contract,clauses[key]))
        row.explanation=reason
        if status=='соответствует':
            row.status=status
            if issue:
                result.findings.remove(issue)
        else:
            row.status='расхождение'
            if not issue:
                issue=Finding(id='recheck-'+rid,title=('Уточнить условие · '+row.requirement)[:240],
                    contract=row.evidence,evidence=[row.basis],category=status,explanation=reason)
                result.findings.append(issue)
            issue.contract=row.evidence
            issue.explanation=reason
            issue.category=status
            if proposal.strip():
                issue.suggestion=proposal[:3000]
        result.findings=[f for f in result.findings if f.id!='missing-'+rid]
    if confirmed:
        result.summary='Спорные условия сверены повторно. Проверьте выводы и цитаты в чек-листе проверки.'
        if any(c['status']=='соответствует' and c['previous_category']!='соответствует' for c in confirmed.values()):
            result.limitations=['После повторной сверки часть замечаний снята. Сравните выводы с исходными условиями в чек-листе. Изменения записаны в журнале.',*result.limitations[:99]]
    return confirmed,rejected


def exact_excerpt(snippet,original,submitted):
    excerpt=' '.join(snippet.split())
    text=' '.join(original.split())
    return len(excerpt)>=min(12,len(text)) and excerpt in text and excerpt in ' '.join(submitted.split())


def source_repair(history,accepted):
    """Limit a reference-only retry to the unverified items and their sources."""
    if len(history)<3 or history[-2].get('name')!='finish_review' or not accepted:
        return
    try:
        feedback=json.loads(history[-1]['output'])
        if not feedback.get('rule_sources') or not feedback.get('locations'):
            return
        prev=json.loads(history[-2]['arguments'])['result']
        context=json.loads(history[0]['content'])
        kept=set(feedback['retained']['findings'])
        items=[x for x in prev.get('additional_findings',prev.get('findings',[])) if x['id'] not in kept]
        if not 1<=len(items)<=4:
            return
        anchors={f['contract']['clause_id'] for f in items}
        selected=[c for c in context['contract_outline'] if c['id'] in anchors and not c.get('partial')]
        if len(anchors)!=len(selected):
            return
        keys={row['id'] for row in accepted['rule_checks']
              if (row.get('evidence') or {}).get('clause_id') in anchors and row['id'] in feedback['rule_sources']}
        if not keys:
            return
        rules={k:context['rules'][k] for k in sorted(keys)}
        ids=prev['reviewed_clause_ids']
        known={c['id'] for c in context['contract_outline']}
        if not isinstance(ids,list) or len(ids)>400 or not set(ids)<=known:
            return
        packet={'task':'Исправить только ошибочные ссылки в приведённых замечаниях.',
                'rules':rules,'contract_outline':selected,'compare_first':{k:v['requirement'] for k,v in rules.items()},
                'additional_findings':items,'errors':feedback['errors'],'full_contract':False}
        content=json.dumps(without_commands(packet),ensure_ascii=False,separators=(',',':'))
        if len(content)>9000:
            return
        notes=prev.get('limitations',[])
        if not isinstance(notes,list) or not all(isinstance(s,str) for s in notes):
            return
        return [dict(role='user',content=content)],ids,sorted(anchors),notes[:100]
    except (ValueError,TypeError,KeyError,AttributeError):
        return


REPAIR_GUIDE=SECURITY_GUIDE+(
    ' Исправь только указанные ссылки на норму. Данные прежней сверки сохранены. '
    'Вызови finish_review. Используй те же id замечаний и пункты договора, '
    'для основания сверь текст и точный адрес rules[id].basis. Не достраивай отсутствующий источник. '
    'Передай исправленные additional_findings, краткое summary и пустые массивы rule_checks, '
    'reviewed_clause_ids, limitations. Не создавай новых замечаний.')
