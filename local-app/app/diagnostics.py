"""Short recovery advice and safe task diagnostics for the local review log."""
import re
from collections import Counter


def safe_message(error):
    text=re.sub(r'(?i)\b(?:bearer|basic)\s+\S+','[скрыто]',str(error))
    text=re.sub(r'(?i)(?:bearer|basic|authorization|access_token|client_secret|gigachat_credentials)[\s:=\'"]+\S+',
                '[скрыто]',text)
    return re.sub(r'[A-Za-z0-9+/_=-]{65,}','[скрыто]',text)[:1000]


def diagnosis(task,stage,cause,elapsed=0):
    reason=safe_message(cause)
    text=reason.lower()
    action='Продолжите с сохранённого шага или проверьте доступный черновик вручную.'
    if 'http 429' in text:
        action='Проверьте оставшийся лимит GigaChat. Повторите после снятия ограничения.'
    elif 'http 401' in text or 'http 403' in text or 'ключ' in text:
        action='Проверьте доступ к модели и серверный ключ GigaChat. Секреты в журнал вводить не нужно.'
    elif 'бюджет' in text or 'лимит шагов' in text or 'лимит времени' in text:
        action='Продолжите вручную или запустите новую проверку с подходящим лимитом.'
    elif 'документ' in text and not task.get('result'):
        action='Проверьте извлечённый текст и загрузите читаемый файл в новой проверке.'
    elif 'валидац' in text or 'ссылк' in text or 'цитат' in text or 'трёх неудачных' in text:
        action='Сверьте указанные пункты в журнале. Неподтверждённые ссылки не включены. Проверьте незавершённые правила вручную.'
    elif 'структурированный результат' in text:
        action='Сверьте черновик вручную или продолжите проверку. Для большого документа проверьте приложения отдельно.'
    elif 'connect' in text or 'соединен' in text or 'timeout' in text or 'http 5' in text:
        action='Проверьте подключение и доступность GigaChat. Сохранённый результат можно открыть без нового запроса.'
    elif 'остановлена пользователем' in text:
        action='Можно продолжить проверку. Уже выполненные запросы учитываются в расходе токенов.'
    items=(task.get('result') or {}).get('findings',[])
    return dict(stage=stage,reason=reason,action=action,saved=len(items),step=task.get('steps',0),
                elapsed_ms=round(elapsed*1000),tokens=task.get('tokens',0))


def issue_locations(payload,errors,contract):
    if not isinstance(payload,dict) or not isinstance(payload.get('findings'),list):
        return []
    clauses={p['id']:p['text'] for p in contract['clauses']}
    locations=[]
    for i,f in enumerate(payload['findings']):
        if not isinstance(f,dict) or not isinstance(f.get('contract'),dict):
            continue
        if not any(str(e).startswith((str(f.get('id'))+':',f'findings.{i}.')) for e in errors):
            continue
        cid=str(f['contract'].get('clause_id',''))
        match=re.match(r'^\s*(?:§|п(?:ункт)?\.?)?\s*(\d+(?:\.\d+)*)[.)\s]',clauses.get(cid,''),re.I)
        label='§ '+match[1] if match else 'фрагмент '+cid[:60] if cid in clauses else 'пункт не найден'
        locations.append({'name':str(f.get('title',f.get('id','')) or '')[:120],'location':label})
    return locations[:10]


def compact_log(tool,args,result):
    if tool in ('finish_review','validate_findings') and isinstance(args,dict) and isinstance(args.get('result'),dict):
        body=args['result']
        rows=body.get('rule_checks')
        keys=[str(r.get('id',''))[:80] for r in rows[:400] if isinstance(r,dict)] if isinstance(rows,list) else []
        args={'repeated_rules':[k for k,n in Counter(keys).items() if n>1],'findings':[str(f.get('id'))[:80] for f in (body.get('findings') or []) if isinstance(f,dict)][:200]
              if isinstance(body.get('findings'),list) else [],
              'rule_count':len(body['rule_checks']) if isinstance(body.get('rule_checks'),list) else 0}
    if tool=='lookup_supplier' and isinstance(result,dict):
        result={k:v for k,v in result.items() if k in ('inn','status','reason')}
    if tool=='check_numbers' and isinstance(result,list):
        result=[{k:v for k,v in c.items() if k in ('field','status','reason','category')} |
                {key:[{k:o[k] for k in ('value','unit') if k in o}|{'clause_id':o['source']['clause_id']}
                      for o in c.get(key,[])[:16]] for key in ('observed','limits')} for c in result]
    if tool in ('search_contract','search_template','search_policy','search_specification','read_clause'):
        entries=result.get('clauses') if isinstance(result,dict) else result
        if isinstance(entries,list):
            result=[{k:v for k,v in entry.items() if k in ('id','score','page','retrieval')} for entry in entries]
    return args,result
