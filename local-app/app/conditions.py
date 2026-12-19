"""Document-derived comparisons and arithmetic. Never assume a tax rate or exchange rate."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re

from .terms import (DIGITS, CURRENCY, LABELS, WORD_AMOUNT, currency,
                    facts, number, reference)


CORE = ('delivery','payment','advance','warranty','total')
ADDITIONAL = ('acceptance','penalty','fine','cap','security','termination','vat','quantity')
MONEY = {'RUB','USD','EUR','CNY'}


def amounts(document):
    values = defaultdict(list)
    if not document:
        return values
    clauses = {p['id']:p for p in document['clauses']}
    for f in facts(document):
        if f.key not in CORE+ADDITIONAL+('balance','prepayments') or ':исключение' in f.scope:
            continue
        if f.key in ('advance','security','balance') and f.unit!='%':
            continue
        if f.key=='total' and f.unit not in MONEY:
            continue
        values[f.key].append({'value':f.value, 'unit':f.unit, 'event':f.event, 'scope':f.scope,
                              'source':reference(document,clauses[f.clause],f.offset)})
    return values


def compare(key, observed, limits, *, exact=False, signing=()):
    row = {'field':key,'label':LABELS[key],'status':'unresolved','observed':observed,'limits':limits}
    if len(observed)!=1 or len(limits)!=1:
        return dict(row,reason='Нет однозначной пары значений')
    a,b=observed[0],limits[0]
    if (key in ('delivery','payment') and a['unit']=='дата' and b['unit']=='кал. дн.'
            and b['event']=='подписания' and ':начало' not in a['scope'] and not exact):
        if len(signing)!=1:
            return dict(row,missing_signing=True,reason='Нет однозначной даты подписания договора. Срок в днях проверить нельзя.')
        start=date.fromisoformat(next(iter(signing)))
        days=(date.fromisoformat(a['value'])-start).days
        if days<0:
            return dict(row,reason=f"Срок наступает раньше даты подписания {start:%d.%m.%Y}. Проверьте даты.")
        interval=dict(a,value=str(days),unit='кал. дн.',event=b['event'])
        check=compare(key,[interval],limits)
        return dict(check,observed=observed,calendar=f"От даты подписания {start:%d.%m.%Y} до указанного срока — {days} кал. дн.")
    if a['unit']!=b['unit']:
        if a['unit'] in MONEY and b['unit'] in MONEY:
            return dict(row,status='mismatch',field='currency',label=LABELS['currency'],
                        category='на согласование',reason='Валюты различаются. Курс не задан, суммы не пересчитывались.')
        return dict(row,reason='Не совпадают или не указаны единицы измерения')
    if a['scope']!=b['scope'] and (a['scope'] and b['scope'] or ':начало' in a['scope']+b['scope']):
        return dict(row,reason='Разные стороны или этапы исполнения')
    if a['event'] and b['event'] and a['event']!=b['event']:
        return dict(row,reason='Различаются события отсчёта')
    if key in ('delivery','payment','acceptance') and a['unit']=='дн.':
        return dict(row,reason='Не указано, рабочие или календарные дни')
    if b['event'] and not a['event'] and not exact:
        return dict(row,reason='В договоре не указано событие отсчёта')
    quote=b['source']['quote'].lower().replace('ё','е')
    x,y = (a['value'],b['value']) if a['unit']=='дата' else (Decimal(a['value']),Decimal(b['value']))
    if exact and key in ('delivery','payment') and x<y and 'точно' not in quote:
        if 'не позднее' in quote or 'не более' in quote:
            return dict(row,status='ok')
        return dict(row,reason='В договоре указан более ранний срок. Уточните, разрешено ли досрочное исполнение.')
    if exact or key=='total':
        bad=x!=y
    elif re.search(r'не менее|минимум|не ниже|как минимум',quote):
        bad=x<y
    elif re.search(r'не более|не дольше|максимум|не выше|не превыша|не позднее',quote):
        bad=x>y
    elif key=='vat' and 'ставка' in quote:
        bad=x!=y
    else:
        return dict(row,reason='Нет однозначного оператора ограничения')
    category='на согласование' if bad and 'согласован' in quote else 'нарушение'
    return dict(row,status='mismatch' if bad else 'ok',category=category)


def numeric_checks(contract,policy,spec=None):
    observed,limits,table=amounts(contract),amounts(policy),amounts(spec)
    signing={f.value for f in facts(contract) if f.key=='signing' and f.unit=='дата' and not f.scope}
    checks=[]
    # Only the explicitly refundable, non-creditable deposit falls outside
    # a limit on advances credited against price. Other fees need review.
    if len(limits['prepayments'])==len(observed['security'])==len(observed['advance'])==1:
        limit=limits['prepayments'][0]
        deposit=observed['security'][0]
        advance=observed['advance'][0]
        norm=limit['source']['quote'].lower().replace('ё','е')
        clause=deposit['source']['quote'].lower().replace('ё','е')
        others=[p for p in contract['clauses'] if p['id'] not in
                (advance['source']['clause_id'],deposit['source']['clause_id']) and
                re.search(r'сбор\w*|взнос\w*|зач[её]т\w*|засчитыва\w*|удержива\w*|доплат\w*',p['text'],re.I)]
        if (not others and limit['unit']=='%' and Decimal(advance['value'])<=Decimal(limit['value'])
                and re.search(r'засчитываем\w* в (?:цену|оплату)',norm)
                and re.search(r'свыше|не более|не превыш|максимум',norm)
                and 'возвращается' in clause and 'не возвращается' not in clause
                and re.search(r'не засчитывается в (?:цену|оплату)',clause)
                and not re.search(r'кроме|исключени|частичн|вправе|если|при условии|удержива',clause)):
            checks.append(dict(field='prepayments',status='ok',observed=[deposit],limits=[limit],
                calendar=f"Аванс {advance['value']}% при лимите {limit['value']}%. Обеспечение возвращается и не засчитывается в цену."))
    for key in CORE+ADDITIONAL:
        norm=table[key] if key=='total' and spec else limits[key]
        if key in CORE or (observed[key] and norm):
            checks.append(compare(key,observed[key],norm,signing=signing))
            if len(observed[key])>1 and len(norm)==1:
                request=None
                for i,item in enumerate(observed[key],1):
                    individual=compare(key,[item],norm,signing=signing)
                    if individual.get('missing_signing'):
                        if request:
                            request.setdefault('other_dates',[]).append(item)
                            continue
                        request=individual
                    if key=='warranty' and item['unit']==norm[0]['unit']=='мес.' and Decimal(item['value'])<Decimal(norm[0]['value']) and 'не менее' in norm[0]['source']['quote'].lower():
                        individual.update(status='mismatch',category='нарушение')
                    individual['field']=f'{key}-{i}'
                    checks.append(individual)
    for key in ('delivery','payment','quantity','penalty','cap','fine','warranty','advance','vat'):
        if not table[key] or not observed[key]:
            continue
        item=compare(key,observed[key],table[key],exact=True)
        same=next((c for c in checks if c['field']==key and c['status']==item['status']
                   and len(c['limits'])==len(c['observed'])==1 and
                   c.get('reason')==item.get('reason') and
                   all(c['limits'][0][k]==table[key][0][k] for k in ('value','unit'))),None)
        if same and item['status']!='ok':
            same['spec_source']=table[key][0]['source']
        elif item['status']!='ok':
            item['field']='spec-'+key
            checks.append(item)
    return checks


def display(entry):
    if entry['unit']=='дата':
        return '.'.join(reversed(entry['value'].split('-')))
    return entry['value']+' '+entry['unit']


def proposed_clause(row, limit):
    """Use only the comparator, event and units established by the source."""
    if row.get('missing_signing'):
        return 'Уточнить дату подписания договора и сверить с ней все указанные сроки.'
    if row.get('reason'):
        return 'Уточнить условие и согласовать единицы и порядок расчёта.'
    key = row['field'].split('-')[0]
    value, unit = limit['value'], limit['unit']
    text = limit['source']['quote'].casefold()
    anchor = {'подписания':'с даты подписания договора', 'приемки':'со дня приёмки товара'}.get(limit['event'])
    if key=='total' and unit in MONEY:
        return f'Общая стоимость договора в соответствии со спецификацией составляет {value} {unit}.'
    upper = re.search('не более|не дольше|не выше|не превыша|максимум', text)
    if key=='advance' and upper and unit=='%':
        return f'Предоплата не превышает {value}% общей стоимости договора.'
    if upper and key in ('delivery','payment') and anchor and unit in ('кал. дн.','раб. дн.'):
        term = 'Срок поставки' if key=='delivery' else 'Срок оплаты'
        days = 'календарных' if unit=='кал. дн.' else 'рабочих'
        if value=='1':
            return f"{term} составляет не более одного {'календарного' if unit=='кал. дн.' else 'рабочего'} дня {anchor}."
        return f'{term} составляет не более {value} {days} дней {anchor}.'
    if key=='warranty' and unit=='мес.' and anchor and re.search('не менее|минимум',text):
        amount='одного месяца' if value=='1' else value+' месяцев'
        return f'Гарантийный срок составляет не менее {amount} {anchor}.'
    return f"Привести условие «{row['label']}» в соответствие с основанием. Ориентир — {display(limit)}."


def numeric_finding(row):
    if row['status']=='ok' or len(row['observed'])!=1 or len(row['limits'])!=1:
        return
    a,b=row['observed'][0],row['limits'][0]
    if row['status']=='unresolved' and row.get('reason')=='Нет однозначного оператора ограничения':
        return
    sources=[b['source']]
    if 'spec_source' in row:
        sources.append(row['spec_source'])
    title=row['label']+(' · сверка со спецификацией' if row['field'].startswith('spec-') else '')
    reason=row.get('calendar','')+' '+row.get('reason','')
    values=list(dict.fromkeys(display(x) for x in [a,*row.get('other_dates',[])]))
    dates=', '.join(values[:20])+(f' и ещё {len(values)-20}' if len(values)>20 else '')
    return dict(id=row['field'],title=title,category=row.get('category','нужны данные'),
                explanation=f"В договоре — {dates}, в основании — {display(b).rstrip('.')}. {reason.strip()}".strip(),
                contract=a['source'],evidence=sources,
                suggestion=proposed_clause(row,b))


def money(value):
    return value.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)


def notice(key,title,ref,explanation,evidence=(),category='нужны данные',suggestion=''):
    return dict(id=key,title=title,category=category,contract=ref,evidence=list(evidence)[:8],
                explanation=explanation,suggestion=suggestion or 'Сверить расчёт с первичными документами и исправить расхождение.')


WRITTEN = re.compile(rf'(?P<n>{DIGITS})\s*(?:{CURRENCY}\s*\.?\s*)?\((?P<w>{WORD_AMOUNT})(?:\s+{CURRENCY})?(?:\s+(?P<coins>\d{{1,2}})\s+коп\w*)?\)')
TAX = re.compile(rf'(в том числе|включая|плюс|сверх)\s+ндс\s*(?:по ставке\s*)?({DIGITS})\s*%\s*(?:в сумме|в размере|составляет|[-—–:=])?\s*({DIGITS})\s*({CURRENCY})')


def arithmetic(contract,policy,spec,other_policies=()):
    contract_amounts = amounts(contract)
    for p in contract['clauses']:
        text=p['text'].lower().replace('ё','е')
        for m in WRITTEN.finditer(text):
            written=number(m['w'])+Decimal(m['coins'] or 0)/100
            if number(m['n'])!=written:
                yield notice('written-'+p['id'],'Цифры и запись прописью различаются',
                             reference(contract,p,m.start()), f"Цифрами указано {m['n']}, прописью — {written}.")
                break
        for m in TAX.finditer(text):
            entries=[a for a in contract_amounts['total'] if a['source']['clause_id']==p['id']]
            if len(entries)!=1 or entries[0]['unit']!=currency(m[4]):
                continue
            base,rate=Decimal(entries[0]['value']),number(m[2])
            tax=money(base*rate/(100+rate if m[1] in ('в том числе','включая') else 100))
            if tax!=number(m[3]):
                yield notice('vat-'+p['id'],'Расчёт НДС',reference(contract,p,m.start()),
                             f'При сумме {base} и ставке {rate}% расчёт даёт {tax}. В тексте указано {m[3]}.')
                break
    for index, doc in enumerate([policy,*other_policies],1):
        for issue in policy_findings(contract,doc,contract_amounts):
            if index>1:
                issue['id']+=f'-policy{index}'
            yield issue
    if spec:
        yield from additional_costs(contract,spec,contract_amounts['total'])
        yield from spec_findings(contract,spec,contract_amounts['total'])


def direct_duties(contract,policy):
    """Match only explicit opposing terms. Silence, exceptions and ambiguous roles need review."""
    documents=r'сертификат|паспорт|декларац|инструкци|руководств'
    consent=r'(?:без|не запрашивая|без получения) (?:согласия|разрешения|согласования) (?:покупател|заказчик)'
    emitted=set()
    for rule in policy['clauses']:
        for norm in re.finditer(r'[^.;!?\n]+',rule['text'].lower().replace('ё','е')):
            n=norm[0]
            if (not re.search(r'обязан|обязател|долж|запреще|не допуска',n)
                    or re.search(r'не (?:обязан|долж|требу)|если|при условии|по запросу|кроме|исключени|по согласованию',n)):
                continue
            doc=re.search(documents,n)
            kinds=[]
            if (doc and 'поставщик' in n and re.search(r'переда|предостав|выда',n)
                    and re.search(r'(?:вместе|одновременно) с (?:товар|оборудован)|при (?:поставке|отгрузке)',n)):
                kinds.append('accompany')
            if ('тар' in n and re.search(r'выв(?:оз|езти)|возврат',n)
                    and re.search(r'за счет поставщика|поставщик\w* [^.;]{0,40}за свой счет',n)):
                kinds.append('packaging')
            if re.search(r'инструкци|руководств',n) and 'на русском языке' in n and 'поставщик' in n:
                kinds.append('language')
            if 'перевозчик' in n and re.search(consent,n) and re.search(r'запрет|запрещ|не допуска',n):
                kinds.append('carrier')
            for kind in kinds:
                for clause in contract['clauses']:
                    for part in re.finditer(r'[^.;!?\n]+',clause['text'].lower().replace('ё','е')):
                        t=part[0]
                        if re.search(r'дубликат|копи[яию]|если|за исключением|не (?:вправе|может|допуска|обязан|несет|оплачива)|запрещ',t):
                            continue
                        if kind=='accompany' and doc[0] in t and re.search(
                                r'(?<!не )(?:только|исключительно) по (?:\w+ ){0,3}запросу',t):
                            title='Документ выдают только по запросу'
                            reason='Положение требует передать документ вместе с товаром. Договор ставит выдачу в зависимость от запроса.'
                            action='Передать обязательный документ вместе с товаром без отдельного запроса.'
                        elif (kind=='packaging' and re.search(r'(вывоз|возврат)\w* (?:оборотн\w+ )?тары',t)
                              and re.search(r'(?:оплачивает|несет) (?:покупатель|заказчик)|за счет (?:покупателя|заказчика)',t)):
                            title='Расходы на возврат тары'
                            reason='По договору возврат тары оплачивает покупатель. Положение возлагает расходы на поставщика.'
                            action='Поставщик вывозит возвратную тару за свой счёт.'
                        elif (kind=='language' and re.search(r'инструкци|руководств',t)
                              and re.search(r'(?<!не )(?:только|исключительно) на \w+ языке',t) and 'русск' not in t):
                            title='Язык документации'
                            reason='Договор предусматривает документацию только на иностранном языке. Положение требует русскую версию.'
                            action='Поставщик передаёт покупателю инструкцию на русском языке.'
                        elif (kind=='carrier' and 'перевозчик' in t and re.search(consent,t)
                              and re.search(r'поставщик\w* (?:вправе|может|имеет право)',t)):
                            title='Привлечение перевозчика'
                            reason='Договор разрешает привлекать перевозчика без согласия покупателя, хотя положение требует согласия.'
                            action='Поставщик привлекает стороннего перевозчика с предварительного согласия покупателя.'
                        else:
                            continue
                        key=f'{kind}-{rule["id"]}-{clause["id"]}'
                        if key in emitted:
                            break
                        emitted.add(key)
                        yield notice(key,title,
                            reference(contract,clause,part.start()),reason,[reference(policy,rule,norm.start())],
                            'нарушение',action)
                        break


def policy_findings(contract,policy,contract_amounts):
    yield from direct_duties(contract,policy)
    yield from linked_payments(contract,policy,contract_amounts)
    seen=set()
    for norm in policy['clauses']:
        text=norm['text'].lower()
        if 'односторонн' not in text or not re.search(r'запрещ|не допуска|не вправе',text):
            continue
        for verb,key,topic in [('измен|менять|повыш','change','цен'),('расторг|отказ','termination','договор')]:
            if not re.search(verb+'|расторжен' if key=='termination' else verb,text) or topic not in text:
                continue
            for clause in contract['clauses']:
                c=clause['text'].lower()
                if ('односторонн' in c and re.search(verb,c) and topic in c and
                    re.search(r'вправе|может|допускается|имеет право',c) and
                    not re.search(r'не (?:вправе|может|допускается|имеет права)|запрещ',c)):
                    if key in seen:
                        break
                    seen.add(key)
                    yield notice(key,LABELS[key],reference(contract,clause),
                        'Договор даёт право на одностороннее действие, для которого в положении указан запрет.',
                        [reference(policy,norm)],'нарушение','Исключить одностороннее действие и согласовать порядок изменения договора.')
                    break


def spec_findings(contract,spec,totals):
    # A missing contract total is not an excuse to attach a random contract quote.
    if len(totals)!=1:
        return
    anchor=totals[0]['source']
    lines=[]
    unit=None
    header={}
    valid=True
    for p in spec['clauses']:
        t=p['text'].lower().replace('ё','е')
        cells=[c.strip() for c in re.split(r'[|;\t]',t)]
        if len(cells)>=3 and re.search(r'количество|кол-во',t) and 'цен' in t:
            header={field:i for i,c in enumerate(cells) for field,pattern in (
                ('qty','количество|кол-во'),('price','цена'),('amount','сумма|стоимость')) if re.search(pattern,c)}
            units={currency(m[0]) for m in re.finditer(CURRENCY,t)}
            unit=next(iter(units)) if len(units)==1 else None
            if re.search(r'скидк|наценк|ндс',t):
                valid=False
                header={}
            continue
        if re.search(r'^итого|^всего',t):
            header={}
            continue
        line_unit=unit
        if {'price','qty'}<=header.keys() and len(cells)>max(header.values()):
            found={k:re.fullmatch(rf'({DIGITS})\s*(?:шт\.?|{CURRENCY}\.?)?',cells[i]) for k,i in header.items()}
            if not all(found.values()):
                valid=False
                continue
            qty,price=number(found['qty'][1]),number(found['price'][1])
            stated=number(found['amount'][1]) if 'amount' in found else None
        else:
            m=re.search(rf'количество\s*[:—-]?\s*({DIGITS})\s*(?:шт|ед).{{0,42}}?цен[аы](?: за единицу)?\s*[:—-]?\s*({DIGITS})\s*({CURRENCY})',t)
            if not m:
                if 'скидк' in t or 'ндс' in t or 'доставк' in t:
                    valid=False
                continue
            qty,price,line_unit=number(m[1]),number(m[2]),currency(m[3])
            stated=None
        calc=money(qty*price)
        source=reference(spec,p)
        lines.append((calc,line_unit,source))
        if stated is not None and calc!=stated:
            valid=False
            yield notice('spec-row-'+p['id'],'Ошибка в строке спецификации',anchor,
                         f'{qty} × {price} = {calc}. В строке указано {stated}.',[source])
    total=amounts(spec)['total']
    if valid and lines and len(total)==1 and {u for _,u,_ in lines}=={total[0]['unit']}:
        target=sum(n for n,_,_ in lines)
        if target!=Decimal(total[0]['value']):
            yield notice('spec-sum','Итог спецификации не сходится',anchor,
                         f"По {len(lines)} строкам получается {target}. В итоговой строке — {total[0]['value']}.",
                         [total[0]['source'],*(s for _,_,s in lines)])


def linked_payments(contract,policy,observed):
    required=amounts(policy)
    limits=required['prepayments'] or required['advance']
    if not observed['security'] or len(limits)!=1 or len(observed['advance'])>1:
        return
    limit=limits[0]
    for security in observed['security']:
        quote=security['source']['quote'].lower().replace('ё','е')
        if not (re.search(r'до (?:начала )?(?:отгрузки|поставки|передачи|отправки)',quote)
                and re.search(r'засчитыва|зачет|в счет оплаты',quote)
                and not re.search(r'не (?:подлежит зачету|засчитыва|входит)|без зачета|в том числе|из них',quote)):
            continue
        paid=Decimal(security['value'])+sum(Decimal(p['value']) for p in observed['advance'])
        norm=limit['source']['quote'].lower().replace('ё','е')
        if not re.search(r'свыше|не более|не превыш|максимум|не выше',norm):
            continue
        if paid>Decimal(limit['value']):
            decision='нарушение' if required['prepayments'] and 'согласован' not in norm else 'на согласование'
            yield notice('prepayment-'+security['source']['clause_id'],'Платёж до поставки засчитывается в цену',
                         security['source'],f"Если включить этот платёж в аванс, получится {paid}% при лимите {limit['value']}%. "
                         "Нужно уточнить назначение платежа и проверить отдельное согласование.",[limit['source']],
                         decision,'Определить цель, порядок возврата и зачёта платежа. Подтвердить допустимый размер предоплаты.')
            return


def additional_costs(contract,spec,declared):
    totals=amounts(spec)['total']
    if len(totals)!=1:
        return
    total=totals[0]
    for p in contract['clauses']:
        t=p['text'].lower()
        if ('обязател' not in t or not re.search(r'отдельн|сверх|дополнительн',t)
                or re.search(r'не обязател|не оплачива|не взима|оплачива\w* отдельно не|входит в|включен[ао]? в|включён[ао]? в',t)):
            continue
        if declared and (not re.search(r'сверх|отдельно оплачива|оплачива\w* отдельно|дополнительно (?:оплачива|уплачива)',t)
                         or len(declared)!=1 or declared[0]['value']!=total['value'] or declared[0]['unit']!=total['unit']):
            continue
        charge = re.search(rf'({DIGITS})\s*({CURRENCY})',t)
        if charge and currency(charge[2])==total['unit'] and number(charge[1])!=Decimal(total['value']):
            combined=number(charge[1])+Decimal(total['value'])
            yield notice('extra-cost-'+p['id'],'Дополнительная стоимость работ',
                         reference(contract,p,charge.start()),
                         f"Если обязательные работы за {charge[1]} оплачиваются сверх спецификации, общая сумма составит {combined} {total['unit']}. Проверьте состав цены.",
                         [total['source']],suggestion='Указать в спецификации, какие работы включены в итоговую сумму.')
