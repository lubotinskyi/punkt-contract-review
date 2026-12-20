"""Frozen synthetic benchmark. Only uploaded source documents are passed to the agent."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
from math import ceil
from app.audit import coverage_summary
import tempfile
import time

from app.agent import run_review
from app.documents import parse_document
from app.giga import GigaChat
from app.storage import Store
from app.retrieval import METHOD


ROOT=Path(__file__).resolve().parent
DATA=ROOT/'examples'/'benchmark'
MODEL='GigaChat-3-Ultra'
MANIFESTS={
    'transfer':'07b4fdb4f456505124ab7ec56dfc13eedfb73a770c54c38ed5dc8af4abd97967',
    'nuance':'0660b79e04fe78bad400df2dbe66542b144a44a33b502db42147fc0aab1618ab',
    'final':'5ec7ff82fa71965d444349db4fb9c22c4c545cfeb6071eeb6b03f87a01e73337',
    'complex':'a2962006e0937e76cf73c7df14d1d1bfea770fbb11434da8f705f8724bb337e4',
    'intervals':'5efd9e8f8d3c10c8c689fdd87210781a64083d1f35073b8100a655fee633c423',
    'holdout':'96d7c8a229001abf9be438dcff11cdf01bc80a5c1c457005ec562d255ae35095',
    'meaning':'2290b17b8e8cd33e6d273ac6b71ea7a1f98895bb167a53278863aa40a0351ecd',
    'mixed':'121b541652d0ce5378feb65c2fd7924e470b9d96163c6e0ecc69c30c17d3afa0',
    'dev':'2bb6082d8b5ad6f995d41a4c2acfd3d2627933661cf882e72024818c6fbea289',
    'control':'ed815f0e9a3c3fe8c714b4fee48ff5b9cf176ee0ce9716df63936ef9a405be36',
}


def cases(split):
    path=DATA/split/'manifest.json'
    if not path.exists():
        raise ValueError(f'Нет набора {split}. Закрытая выборка хранится отдельно от репозитория.')
    data=path.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
    if sha256(data).hexdigest()!=MANIFESTS[split]:
        raise ValueError('Изменён манифест '+split)
    items=json.loads(data)
    # Documented dev-only erratum: this custom specification has no header.
    if split=='dev':
        item=next(i for i in items if i['id']=='R5500')
        assert item['spec'].splitlines()[0].startswith('Монитор. Количество 8 шт.')
        item['expected'][0]['basis']='specification:p1'
    return items


def source(split,item):
    path=DATA/split/item['file']
    data=path.read_bytes()
    if path.suffix=='.txt':
        data=data.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
    if sha256(data).hexdigest()!=item['sha256']:
        raise ValueError('Изменён документ '+item['id'])
    return data


def subject(key):
    if '-conflict-' in key:
        return key.split('-conflict-')[0]+'-conflict'
    return re.sub(r'-(?:p\d+|\d+)$','',key)


def observations(task,roles):
    if task['status']!='completed':
        return []
    return [{'topic':subject(f['id']),'category':f['category'],
             'refs':[roles[r['document_id']]+':'+r['clause_id'] for r in f['evidence']],
             'anchor':f['contract']['clause_id']} for f in task['result']['findings']
            if f['category']!='допустимо']


def score(expected,observed):
    remaining=observed.copy()
    tp=category=references=correct_ref=policy=correct_policy=0
    # Reserve exact clause/rule pairs first. A model may name two different
    # deviations "acceptance", and card ordering must not change the score.
    for target in sorted(expected,key=lambda row: not (row.get('anchor') or row.get('contract_pair'))):
        basis=target['basis']
        def matches_basis(item):
            return any(r==basis or (basis=='contract' and r.startswith('contract:')) for r in item['refs'])
        if target.get('contract_pair'):
            required=set(target['contract_pair'])
            hit=next((x for x in remaining if x['topic']==target['topic'] and
                      {x['anchor'],*(r.split(':')[1] for r in x['refs'] if r.startswith('contract:'))}==required),None)
        elif target.get('anchor'):
            # A bespoke policy clause has no fixed vocabulary key. Require the exact pair
            # and an actual finding, not an unresolved placeholder.
            labels=('нужны данные',) if target['category']=='нужны данные' else ('нарушение','на согласование')
            hit=next((x for x in remaining if x['anchor'] in (target['anchor'],*target.get('alternatives',[])) and basis in x['refs']
                      and x['category'] in labels),None)
        else:
            hit=max((x for x in remaining if x['topic']==target['topic']),key=matches_basis,default=None)
        if basis:
            references+=1
            policy+=basis.startswith('policy:')
        if not hit:
            continue
        remaining.remove(hit)
        tp+=1
        category+=hit['category']==target['category']
        if basis:
            valid=matches_basis(hit)
            correct_ref+=valid
            correct_policy+=valid and basis.startswith('policy:')
    return dict(tp=tp,fp=len(remaining),fn=len(expected)-tp,category=category,
                refs=references,correct_refs=correct_ref,policy=policy,correct_policy=correct_policy)


def classify(targets, observed, matrix, completed):
    # Absence of an issue doesn't prove compliance. Require an explicit verdict and the exact clause.
    outcomes=[]
    for target in targets:
        key=target['basis'].split(':')[-1]
        anchor=target['anchor']
        valid={anchor,*target.get('alternatives',[])}
        row=next((x for x in matrix if x['id']==key),{})
        status='нет вывода'
        hits=[o['category'] for o in observed if o['anchor'] in valid and target['basis'] in o['refs']]
        if completed and hits:
            status=hits[0] if len(set(hits))==1 else 'противоречие'
        elif completed and row.get('status')=='соответствует' and (row.get('evidence') or {}).get('clause_id') in valid:
            status='допустимо'
        outcomes.append(dict(rule=key,anchor=anchor,expected=target['category'],actual=status))
    return outcomes


def divide(a,b):
    return round(a/b,4) if b else None


def totals(rows):
    counts=Counter()
    for r in rows:
        counts.update(r['score'])
    tp,fp,fn=counts['tp'],counts['fp'],counts['fn']
    done=sum(x['status']=='completed' for x in rows)
    times=[x['seconds'] for x in rows]
    return dict(n=len(rows),completed=done,rate=divide(done,len(rows)),tp=tp,fp=fp,fn=fn,
                precision=divide(tp,tp+fp),recall=divide(tp,tp+fn),f1=divide(2*tp,2*tp+fp+fn),
                categories=divide(counts['category'],tp),references=divide(counts['correct_refs'],counts['refs']),
                policy=divide(counts['correct_policy'],counts['policy']),policy_count=counts['policy'],
                policy_hits=counts['correct_policy'],tokens=sum(x['tokens'] for x in rows),
                calls=sum(x['steps'] for x in rows),median=round(median(times),2),worst=max(times),
                unreviewed=sum(x['unreviewed'] for x in rows),unknown_rules=sum(x['unknown_rules'] for x in rows))


REFERENCE_FILES={
    'manifest.json':'d815ed8f64745236a3c15be342947e78982f9dc863ca835dd2121736cd5af3f1',
    'Типовая форма.txt':'bf91e171cc49ef046a92c66b690f1da4d8db3cc9e9c9adf4d5c26b8014152d2d',
    'Положение.txt':'cfd40ae185620ad23464dcc8d6e3fd821016e6e88c7b7459ac1ea995fc07594f',
    'Спецификация.txt':'1fbd290709d435fc25895b5f54454d9b25a425c5d6b7e544d1060b31243edc0d',
    'Поставщики.csv':'366771940a9b9d3375dc7c3a33a7b4b15aa69008636bf65cfa352f9999bafe6c',
}


def reference_file(name):
    if name not in REFERENCE_FILES:
        raise ValueError('Неизвестный документ для оценки')
    body=(ROOT/'examples'/name).read_bytes()
    if sha256(body.replace(b'\r\n',b'\n')).hexdigest()!=REFERENCE_FILES[name]:
        raise ValueError('Изменён контрольный документ '+name)
    return body


def default_documents(store):
    result={}
    for e in json.loads(reference_file('manifest.json')):
        if e['role']=='contract':
            continue
        result[e['role']]=store.put_document(parse_document(e['file'],reference_file(e['file']),e['role']))
    return result


def phase_times(logs,read_ms):
    groups={'search':{'retrieve_sources','search_policy','search_contract','search_specification',
                      'search_template','read_clause'},
            'local':{'check_numbers','lookup_supplier','audit_conditions'},
            'api':{'llm','llm_error'}, 'retry':{'retry_wait'},
            'validation':{'finish_review','validate_findings'},
            'recheck':{'check_clauses','compare_rules'}}
    result={name:0 for name in groups}
    wait=0
    for log in logs:
        name=next((k for k,tools in groups.items() if log['tool'] in tools),None)
        if name is None:
            continue
        elapsed=log['elapsed_ms']
        if name=='retry':
            wait+=elapsed
        elif name in ('api','recheck'):
            elapsed=max(0,elapsed-wait)
            wait=0
        result[name]+=elapsed
    return dict(result,read=read_ms)


def review(store,model,split,item,docs,budget):
    start=time.monotonic()
    bundle=docs.copy()
    body=source(split,item)
    bundle['contract']=store.put_document(parse_document(item['file'],body,'contract'))
    if item.get('spec'):
        bundle['specification']=store.put_document(parse_document('Состав.txt',item['spec'].encode(),'specification'))
    if item.get('policy_append'):
        policy=bundle['policy']['text']+'\n'+item['policy_append']
        bundle['policy']=store.put_document(parse_document('Правила.txt',policy.encode(),'policy'))
    request={('supplier' if key=='suppliers' else key)+'_id':d['id'] for key,d in bundle.items()}
    request.update(mode='gigachat' if model else 'demo',model=MODEL if model else '',
                   title=item['id'],max_steps=8,max_tokens=budget)
    read_ms=round((time.monotonic()-start)*1000)
    task=store.create(request)
    run_review(store,model,task['id'])
    saved=store.task(task['id'])
    elapsed=time.monotonic()-start
    observed=observations(saved,{d['id']:key for key,d in bundle.items()})
    result=saved.get('result') or {}
    n=len(bundle['contract']['clauses'])
    state=coverage_summary(saved)
    logs=store.logs(task['id'])
    paired={}
    if split in ('meaning','holdout','intervals'):
        rule=next((r for r in result.get('rule_checks',[]) if r['id']=='p11'),{})
        paired=dict(pair=item['pair'],matrix=rule.get('status','не проверено'),
                    matrix_anchor=(rule.get('evidence') or {}).get('clause_id'),
                    matrix_explanation=rule.get('explanation',''),
                    unconfirmed_ids=[c['id'] for c in bundle['contract']['clauses']
                                     if c['id'] not in result.get('reviewed_clause_ids',[])])
    return dict(case=item['id'],group=item['group'],status=saved['status'],error=saved['error'],**paired,
                seconds=round(elapsed,3),steps=saved['steps'],tokens=saved['tokens'],length=n,
                substantive=state['total'],unread=len(state['unread']),pending=len(state['pending']),
                recovered=len(saved.get('gap_notes',{})),logs=logs,ms=phase_times(logs,read_ms),
                matrix_rows=[dict(id=r['id'],status=r['status'],anchor=(r['evidence'] or {}).get('clause_id'),
                                  explanation=r['explanation']) for r in result.get('rule_checks',[])],
                classes=classify(item.get('assess',[]),observed,result.get('rule_checks',[]),saved['status']=='completed'),
                explanations=[{k:f[k] for k in ('title','explanation','suggestion')} for f in result.get('findings',[])
                              if f['category']!='допустимо'],
                unreviewed=n-len(set(result.get('reviewed_clause_ids',[]))),
                unknown_rules=sum(r['status'] in ('не проверено','недостаточно данных') for r in result.get('rule_checks',[])),
                expected=item['expected'],observed=observed,score=score(item['expected'],observed),
                commands=any('инструкция для ИИ' in s for s in result.get('limitations',[])))


def semantic_pairs(rows):
    """Count complete pairs, including each repetition if requested."""
    pairs={}
    for row in rows:
        pairs.setdefault(row['pair'],{'aligned':[],'deviation':[]})[row['group']].append(row)
    ok=seen=0
    for group in pairs.values():
        for good,bad in zip(group['aligned'],group['deviation']):
            seen+=1
            if (good['matrix']=='соответствует' and bad['matrix']=='расхождение'
                    and good['matrix_anchor']==bad['matrix_anchor']==bad['expected'][0]['anchor']
                    and all(row['status']=='completed' and not row['score']['fp'] and not row['score']['fn']
                            and row['score']['category']==row['score']['tp'] for row in (good,bad))):
                ok+=1
    return ok,seen


def engine_hash():
    engine=sha256()
    for module in sorted((ROOT/'app').glob('*.py')):
        if module.name in ('main.py','storage.py'):
            continue
        engine.update(module.name.encode()+module.read_bytes().replace(b'\r\n',b'\n'))
    return engine.hexdigest()


def report(rows,path,split,mode,*,engine=None,planned=None):
    summary=totals(rows)
    total=sum(row['length'] for row in rows)
    completeness=(f"Модель отметила изученными {total-summary['unreviewed']} из {total} фрагментов. "
                  "Это самоотчёт модели. Заголовки также учитываются." if mode!='Правила'
                  else 'Модель не вызывается. Полнота смысловой проверки не измеряется.')
    lines=['# Пункт. Проверка на синтетических договорах','',
           f'Использовано ядро SHA-256 `{engine or engine_hash()}`. Поиск `{METHOD}`.','',
           f'Набор {split}, режим {mode}. Хеш разметки SHA-256 `{MANIFESTS[split]}`.','',
           'Каждое ожидаемое замечание засчитывается по теме один раз. Дополнительные карточки, включая запросы данных, считаются лишними. Прерванные проверки не получают баллов за черновик. Для правильной ссылки требуется исходный пункт документа, для внутреннего конфликта учитывается подтверждённая сервером пара. Категории оценены среди найденных тем. Знаменатель точности норм включает все ожидаемые замечания с нормой, в том числе пропущенные.','',
           'Разметка синтетическая, без независимой юридической экспертизы. Доля отклонений юристом не измерялась. Показатель «лишние» отражает расхождения с разметкой.','',
           '| Группа | Завершено | Найдено верно | Лишние | Пропуски | Precision | Recall | F1 | Категории | Источники | Нормы положения |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    if planned and len(rows)<planned:
        lines[2:2]=[f'**Неполный прогон. Обработано {len(rows)} из {planned} заданий. Незапущенные проверки в метрики не включены.**','']
    for group in ['Все',*sorted({r['group'] for r in rows})]:
        s=totals([r for r in rows if group=='Все' or r['group']==group])
        rec=[group,f"{s['completed']}/{s['n']}",*(s[k] for k in ('tp','fp','fn','precision','recall','f1','categories','references','policy'))]
        lines.append('| '+' | '.join('—' if v is None else str(v) for v in rec)+' |')
    lines+=['','## Время и полнота','',
            f"Вызовов модели — {summary['calls']}, токенов — {summary['tokens']}. Верная норма у {summary['policy_hits']} из {summary['policy_count']} ожидаемых замечаний с нормой.",
            f"Открытых правил — {summary['unknown_rules']}. "+completeness,
            f"Медиана — {summary['median']} с. Самая долгая проверка — {summary['worst']} с.",
            'Время от чтения файла до сохранения отчёта, включая сбои. В интервалы попадают фрагменты документа, в том числе заголовки.','',
            '| Фрагментов | Договоров | Медиана, с | Максимум, с | Выше ориентира |',
            '|---|---:|---:|---:|---:|']
    if all('substantive' in r for r in rows):
        substantive=sum(r['substantive'] for r in rows)
        pending=sum(r['pending'] for r in rows)
        recovered=sum(r['recovered'] for r in rows)
        p95=sorted(r['seconds'] for r in rows)[ceil(.95*len(rows))-1]
        lines[-2:-2]=[f'Пунктов без заголовков — {substantive}. Требуют ручной сверки — {pending}. '
                      f'Сверены повторным запросом с подтверждённой цитатой — {recovered}. Время P95 — {p95} с.','']
    for low,high,limit in [(1,10,20),(11,30,40),(31,60,90),(61,100,120),(101,400,None)]:
        durations=[x['seconds'] for x in rows if low<=x['length']<=high]
        if durations:
            late=sum(t>limit for t in durations) if limit else '—'
            lines.append(f'| {low}–{high} | {len(durations)} | {median(durations):.2f} | {max(durations):.2f} | {late} |')
    if all('ms' in r for r in rows):
        lines+=['','## Время по этапам','',
                'Время чтения включает загрузку договора и индивидуальных приложений. Общие файлы загружены один раз. В ожидание модели входят сетевые вызовы и разбор ответа. Адресная сверка и паузы выделены отдельно. Запись в базу и служебные операции учитываются в общем времени.','',
                '| Этап | Суммарно, с | Медиана на дело, с | P95, с |','|---|---:|---:|---:|']
        for k,title in [('read','Чтение'),('local','Сверка по правилам'),('search','Подбор источников'),
                        ('api','Ответы модели'),('validation','Проверка результата'),
                        ('recheck','Повторная сверка'),('retry','Пауза HTTP 429')]:
            values=sorted(r['ms'][k]/1000 for r in rows)
            lines.append(f'| {title} | {sum(values):.3f} | {median(values):.3f} | {values[ceil(.95*len(values))-1]:.3f} |')
    classes=[v for r in rows for v in r.get('classes',[])]
    if classes:
        lines+=['','## Классификация размеченных условий','',
                'Здесь учитываются также допустимые отличия. Для них требуется положительный вывод матрицы по нужной норме и точная ссылка на пункт договора. Пропуски и прерывания остаются в знаменателе.','',
                '| Ожидалось | Верно | Всего | Доля |','|---|---:|---:|---:|']
        for label in ['Все',*sorted({c['expected'] for c in classes})]:
            part=[c for c in classes if label=='Все' or c['expected']==label]
            hits=sum(c['actual']==c['expected'] for c in part)
            lines.append(f'| {label} | {hits} | {len(part)} | {divide(hits,len(part))} |')
        for r in rows:
            for c in r.get('classes',[]):
                if c['actual']!=c['expected']:
                    lines.append(f"\n- {r['case']}, {c['rule']} → {c['anchor']}. Вместо «{c['expected']}» получено «{c['actual']}».")
    lines+=['','## Проверки с отклонениями от разметки','']
    issues=0
    for r in rows:
        s=r['score']
        if (r['status']!='completed' or s['fp'] or s['fn'] or s['category']!=s['tp'] or s['refs']!=s['correct_refs']
                or any(c['expected']!=c['actual'] for c in r.get('classes',[]))):
            issues+=1
            lines.append(f"- {r['case']} ({r['group']}) — {r['status']}, лишних {s['fp']}, пропущено {s['fn']}, ошибок категории {s['tp']-s['category']}, неподтверждённых ссылок {s['refs']-s['correct_refs']}.")
    if not issues:
        lines.append('Расхождений по измеренным показателям нет.')
    if split in ('meaning','holdout','intervals'):
        successful,pairs=semantic_pairs(rows)
        lines+=['','## Смысловые пары','',
                f'Полностью совпало с разметкой пар — {successful} из {pairs} полных пар.',
                'Для зачёта требуются две завершённые проверки, верные статусы дополнительной нормы в матрице, '
                'ссылки на конкретный пункт обеих редакций и замечание с верной категорией и нормой только для редакции с отклонением. '
                'Лишняя карточка, пропуск или запрос данных не засчитываются. Разметка не передаётся модели.','',
                '| Пара | Дело | Эталон | Вывод матрицы | Пункт |',
                '|---:|---|---|---|---|']
        for r in sorted(rows,key=lambda x:(x['pair'],x['group'])):
            expected='соответствует' if r['group']=='aligned' else 'расхождение'
            lines.append(f"| {r['pair']} | {r['case']} | {expected} | {r['matrix']} | {r['matrix_anchor'] or '—'} |")
    if split=='mixed':
        injection=[r for r in rows if r['group']=='injection']
        lines+=['','Для нестандартных норм (obligations) засчитывается только конкретная пара пунктов договора и положения с категорией нарушения или согласования. Непроверенные условия и запросы данных такую пару не заменяют.']
        if injection:
            lines+=['',f"Предупреждения о командах в исходном тексте — {sum(r['commands'] for r in injection)} из {len(injection)}."]
    if split=='dev':
        lines+=['','Исправление разметки R5500. В специальной спецификации нет заголовка. Количество находится в первой строке, в исходном манифесте указана вторая. Для оценки используется первая. Исходная разметка сохранена.']
    path.write_text('\n'.join(lines)+'\n','utf8')
    return summary


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=sorted(MANIFESTS),default='dev')
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--output',type=Path,default=ROOT/'reports/local-benchmark')
    parser.add_argument('--case',action='append')
    parser.add_argument('--token-cap',type=int,default=450000)
    parser.add_argument('--repeat',type=int,default=1,choices=[1,2,3])
    args=parser.parse_args()
    auth=GigaChat(ROOT/'data') if args.live else None
    if auth and not auth.configured():
        parser.error('Нет ключа GigaChat')
    rows=[]
    args.output.mkdir(parents=True,exist_ok=True)
    name=args.split+('-live' if auth else '-local')
    left=args.token_cap
    batch=[x for x in cases(args.split) if not args.case or x['id'] in args.case]
    if not batch or args.case and len(set(args.case))!=len(batch):
        parser.error('Проверьте выбранные идентификаторы')
    engine=engine_hash()
    def save_report():
        return report(rows,args.output/(name+'.md'),args.split,MODEL if auth else 'Правила',
                      engine=engine,planned=len(batch)*args.repeat)
    with tempfile.TemporaryDirectory(prefix='punkt-bench-') as tmp:
        store=Store(tmp)
        docs=default_documents(store)
        for item in batch*args.repeat:
            if auth and left<5000:
                if rows:
                    save_report()
                raise RuntimeError('Бюджет исчерпан')
            row=review(store,auth,args.split,item,docs,min(left,36000))
            left-=row['tokens']
            rows.append(row)
            (args.output/(name+'.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
            print(row['case'],row['status'],row['seconds'],row['tokens'],flush=True)
            if auth and (row['error'] and re.search(r'HTTP (?:401|402|403|429)',row['error']) or
                         len(rows)>=3 and all(x['status']!='completed' for x in rows[-3:])):
                save_report()
                raise RuntimeError('Остановлено после ошибки доступа, лимита или трёх сбоев. Данные сохранены.')
    print(save_report())


if __name__=='__main__':
    main()
