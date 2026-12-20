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
    'Для каждого rule_id верни одну строку checks. Перечитай связанные пункты вместе. '
    'В clause_id укажи ключ с решающим условием (состав перечня, исключение), не отсылку к нему. '
    'В excerpt скопируй точные 3–7 слов этого условия. Объясни разрешённое действие и круг лиц. '
    'Если можно исполнить договор и нарушить прямую норму, укажи этот сценарий и статус «нарушение» '
    'или «на согласование» при явно разрешённом согласовании. Иначе статус «соответствует». '
    'Сопоставь роли в сделке, а не названия сторон. Если должник делает работу штатными силами, '
    'учти это при проверке запрета привлечь третьих лиц. Перефразирование допустимо. Если правило '
    'запрещает действие и исполнение точного условия договора уже исключает его, запрет соблюдён. '
    'Не добавляй требований к форме слов или документов, которых нет в норме. '
    'Не выводи отсутствие условия во всём договоре из неполного текста. Если решение невозможно, '
    'укажи «нужны данные» и недостающий факт. Номера пунктов не придумывай.')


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
        if (target and re.search(r'(?:из|по|согласно)\s+(?:п(?:ункт[ау]?|\.)|§)\s*\d+(?:\.\d+)*[.]?$',texts[key],re.I)
                and key in links.get(target,{}).values()
                and re.search(r'относятся|включены|входят|являются|[—:]',texts[target],re.I)):
            relevant=[target]
        elif not issue:
            continue
        clauses=bundle
        rules[row.id]=row.requirement
        pairs[row.id]=relevant
    if rules:
        return without_commands(dict(rules=rules,clauses=clauses,pairs=pairs))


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
        if count[rid]!=1 or key not in packet['pairs'][rid] or not 8<=len(reason.strip())<=1000:
            rejected[rid]='Ответ повторён, неверно выбран пункт или не указано объяснение'
            continue
        if not exact_excerpt(snippet,clauses[key]['text'],packet['clauses'][key]):
            rejected[rid]='Отрывок не совпадает с исходным пунктом'
            continue
        row=rows[rid]
        issue=next((f for f in result.findings if row.basis in f.evidence and not f.id.startswith('missing-')),None)
        if status not in ('соответствует','нарушение','на согласование'):
            rejected[rid]='Модель не смогла сопоставить условия однозначно'
            continue
        if not issue and status!='соответствует' and len(result.findings)>=200:
            rejected[rid]='Достигнут лимит замечаний'
            continue
        rejected.pop(rid,None)
        confirmed[rid]={'previous':(issue.contract if issue else row.evidence).clause_id,'clause_id':key,
                        'previous_category':issue.category if issue else row.status,'status':status}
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
        result.summary='Спорные условия сверены повторно. Проверьте выводы и цитаты в матрице правил.'
        if any(c['status']=='соответствует' and c['previous_category']!='соответствует' for c in confirmed.values()):
            result.limitations=['После повторной сверки часть замечаний снята. Сравните выводы с исходными условиями в матрице. Изменения записаны в журнале.',*result.limitations[:99]]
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
