"""Comparable facts in Russian supply contracts. No statutory defaults are assumed."""
import re
from collections import defaultdict
from functools import lru_cache
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


def _lexicon():
    groups = [
        ('ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать', 0, 1),
        ('одного двух трех четырех пяти шести семи восьми девяти десяти одиннадцати двенадцати тринадцати четырнадцати пятнадцати шестнадцати семнадцати восемнадцати девятнадцати', 1, 1),
        ('первый второй третий четвертый пятый шестой седьмой восьмой девятый десятый', 1, 1),
        ('двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто', 20, 10),
        ('двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста', 20, 10),
        ('сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот', 100, 100),
    ]
    words = {'одна':1,'одно':1,'одну':1,'одной':1,'две':2}
    for group, start, step in groups:
        words.update({w:start+i*step for i,w in enumerate(group.split())})
    return words


WORDS = _lexicon()
SCALES = {word:scale for scale,forms in [
    (1000,'тысяч тысяча тысячи тысячу'), (10**6,'миллионов миллиона миллион'),
    (10**9,'миллиардов миллиарда миллиард')] for word in forms.split()}
WORD = '(?:' + '|'.join(sorted(WORDS.keys() | SCALES.keys(),key=len,reverse=True)) + r')\b'
WORD_AMOUNT = rf'{WORD}(?:\s+{WORD}){{0,14}}'
DIGITS = r'(?:\d{1,3}(?:\s\d{3}){1,5}|\d{1,18})(?:[,.]\d{1,6})?'
AMOUNT = rf'(?<![\w.,])(?:{DIGITS}|{WORD_AMOUNT})(?!\w)'
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
DATE = re.compile(r'(?<!\w)(?:\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{4}-\d\d-\d\d|[«„“"]?\d{1,2}[»“”"]?\s+(?:'+
                  '|'.join(MONTHS)+r')\s+\d{4})\b')


def number(text):
    text = text.lower().replace('ё','е')
    if text[0].isdigit():
        return Decimal(re.sub(r'\s','',text).replace(',','.'))
    value = group = 0
    for word in text.split():
        if word in SCALES:
            value += (group or 1) * SCALES[word]
            group = 0
        else:
            group += WORDS[word]
    return Decimal(value + group)


def parse_date(text):
    day,month,year = re.split(r'[./\s»“”"-]+', text.lstrip('«„“"'))
    if len(day)==4:
        day,year = year,day
    try:
        return date(int(year), MONTHS.index(month)+1 if month in MONTHS else int(month), int(day)).isoformat()
    except ValueError:
        return None


LABELS = {
    'delivery':'Срок поставки', 'payment':'Срок оплаты', 'signing':'Дата заключения договора',
    'validity':'Срок действия договора', 'acceptance':'Приёмка', 'advance':'Предоплата',
    'warranty':'Гарантия', 'total':'Сумма договора', 'quantity':'Количество товара',
    'currency':'Валюта договора', 'penalty':'Неустойка', 'cap':'Предел ответственности',
    'inn':'ИНН', 'kpp':'КПП', 'account':'Расчётный счёт', 'bic':'БИК', 'address':'Адрес поставки',
    'specification':'Номер спецификации', 'security':'Обеспечительный платёж',
    'prepayments':'Совокупные платежи до передачи товара',
    'balance':'Окончательный платёж', 'vat':'НДС', 'fine':'Штраф',
    'termination':'Уведомление о расторжении', 'change':'Изменение условий',
}

CURRENCY = r'(?:руб(?:лей|ля|ль)?\b|₽|rub\b|евро\b|eur\b|€|доллар\w*|usd\b|\$|юан\w*|cny\b)'
PERCENT = r'(?:%|процент(?:ов|а)?\b)'
DAYS = r'(?:(?:рабоч|календарн|банковск)\w*\s+)?(?:дн(?:я|ей|и)|день)\b'
MEASURE = re.compile(
    rf'(?P<n>{AMOUNT})(?:-й)?(?:\s*\((?P<words>{WORD_AMOUNT})\))?\s*'
    rf'(?P<unit>{DAYS}|месяц(?:а|ев)?\b|мес\b|год(?:а)?\b|лет\b|недел\w+\b|{PERCENT}|'
    rf'{CURRENCY}|шт(?:ук\w*)?\b|единиц\w*\b|ед\b|комплект\w*\b|тонн\w*\b|кг\b)')
SUBJECT = re.compile(
    r'\b(?P<security>обеспечительн\w+ платеж|обеспечение исполнения)|'
    r'\b(?P<termination>расторжен\w*|односторонн\w+ отказ\w*)|'
    r'\b(?P<validity>договор действует|срок действия договора|действие договора)|'
    r'\b(?P<signing>дата (?:заключения|подписания)|договор (?:подписан|заключен))|'
    r'\b(?P<warranty>гаранти\w*)|\b(?P<acceptance>приемк\w*|проверка (?:качества|количества))|'
    r'\b(?P<advance>аванс\w*|предоплат\w*|предварительн\w+ оплат\w*)|'
    r'\b(?P<payment>оплат\w*|оплач\w*|уплач\w*|платеж\w*|расчет\w*|перечисл\w*|постоплат\w*)|'
    r'\b(?P<delivery>поставк\w*|поставить|поставля(?:ется|ются|ет|ют)|поставлен(?:о|а|ы)?\b|отгруз\w*|'
    r'переда(?:ча|чи|ть|ется|ются|ет|ют|н\w*)|достав\w*)')
TOTAL = re.compile(r'\b(?:(?:общ\w+|итогов\w+) (?:цен\w*|стоимост\w*|сумм\w*)|(?:цена|сумма|стоимость) (?:настоящего )?договора|итого|всего к оплате)\b')
PCT_SUBJECT = re.compile(
    r'\b(?P<vat>ндс)|\b(?P<security>обеспечительн\w+ платеж|обеспечение исполнения)|'
    r'\b(?P<advance>предоплат\w*|аванс\w*|предварительн\w+ оплат\w*)|'
    r'\b(?P<balance>окончательн\w+ (?:расчет|платеж|оплат)\w*|остат\w*|оставш\w*)|'
    r'\b(?P<cap>предел\w* ответственности|ограничение ответственности|ответственность ограничена)|'
    r'\b(?P<penalty>неустойк\w*|пен[ияе]\w*)|\b(?P<fine>штраф\w*)')
EVENT = re.compile(r'\b(?:после|от|с даты|с момента|со дня|с момента получения|с дня)\s+(?:его |фактической )?'
                   r'(?P<what>подписания акта|подписания|заключения|приемки|получения|оплаты|предоплаты|'
                   r'поступления|заявки|отгрузки|поставки|доставки|передачи|выставления)(?: (счета|товара|заявки|аванса|денег))?')
PARTY = re.compile(r'\b(поставщик|продав|покупател|заказчик)\w*')
LOT = re.compile(r'\b(?:(перв|втор|трет|четверт|пят|последн)\w*|(\d+)(?:-?[аяойею]{1,2})?)\s+(парти|этап|транш)\w*'
                 r'|\b(парти|этап|транш)\w*\s*№?\s*(\d+)\b')
EXCEPTION = re.compile(r'\b(?:в порядке исключения|за исключением|в случае|допускается на|при условии|по дополнительному соглашению)\b')
DETAILS = re.compile(r'\b(?:(?P<inn>инн)|(?P<kpp>кпп)|(?P<bic>бик)|(?P<account>р/с|расчетный счет))'
                     r'(?:\s+банка)?(?:\s+(?:поставщика|покупателя|заказчика|продавца))?\s*[:№—-]?\s*(\d{9,20})\b')


@dataclass(frozen=True)
class Fact:
    key: str
    value: str
    unit: str
    clause: str
    event: str = ''
    scope: str = ''
    offset: int = 0

    @property
    def display(self):
        if self.unit == 'дата':
            return '.'.join(reversed(self.value.split('-')))
        return (self.value+' '+self.unit).strip()


def decimal_text(value):
    return format(value, 'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else str(value)


def currency(unit):
    if re.match(r'руб|₽|rub',unit): return 'RUB'
    if re.match(r'евро|eur|€',unit): return 'EUR'
    if re.match(r'доллар|usd|\$',unit): return 'USD'
    return 'CNY'


def scope(text):
    m = LOT.search(text)
    if not m:
        return ''
    ordinal = {'перв':'1','втор':'2','трет':'3','четверт':'4','пят':'5','последн':'последняя'}
    return (m[3] or m[4]) + (ordinal.get(m[1]) or m[2] or m[5])


def party(text):
    matches = list(PARTY.finditer(text))
    if not matches:
        return ''
    return 'покупатель' if matches[-1][1] in ('покупател','заказчик') else 'поставщик'


def event(text):
    m = EVENT.search(text)
    if not m:
        return ''
    return {'заключения':'подписания', 'подписания акта':'приемки'}.get(m[1], m[1]) + (' '+m[2] if m[2] else '')


def last(pattern, text):
    matches = list(pattern.finditer(text))
    return matches[-1].lastgroup if matches else ''


def temporal_subject(prefix):
    phrase = EVENT.sub('',prefix)
    if re.search(r'\b(?:аванс|предоплат)\w*',phrase) and not re.search(r'\b(?:остаток|постоплат|окончательн)',phrase):
        return 'advance'
    return last(SUBJECT,phrase)


def measure_value(raw,unit):
    if re.fullmatch(PERCENT,unit):
        return raw, '%'
    if re.fullmatch(CURRENCY,unit):
        return raw, currency(unit)
    if re.fullmatch(DAYS,unit):
        return raw, {'раб':'раб. дн.', 'кал':'кал. дн.', 'бан':'банк. дн.'}.get(unit[:3], 'дн.')
    if unit.startswith(('год','лет')):
        return raw*12, 'мес.'
    if unit.startswith('мес'):
        return raw, 'мес.'
    if unit.startswith('недел'):
        return raw, 'нед.'
    return raw, 'кг' if unit=='кг' else 'т' if unit.startswith('тонн') else 'компл.' if unit.startswith('комплект') else 'шт.'


def clause_facts(clause):
    """Keep the original clause and offset so long citations include the actual value."""
    text = clause['text'].lower().replace('ё','е').replace('\xa0',' ')
    cid = clause['id']
    heading = re.match(r'^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?(предоплата|аванс|гарантия|приемка|срок поставки|срок оплаты)\.',text)
    for m in DETAILS.finditer(text):
        key = next(k for k,v in m.groupdict().items() if v)
        yield Fact(key,m[5],'',cid,scope=party(text[:m.end()]) or 'поставщик',offset=m.start())
    address = re.search(r'(?:адрес|место) (?:поставки|доставки|передачи товара)\s*[:—-]?\s*(.{3,180})',text)
    if address:
        value = re.sub(r'\s+', ' ', address[1]).strip(' .')
        yield Fact('address',value,'',cid,scope=scope(text),offset=address.start())
    for m in re.finditer(r'\bспецификаци\w*\s*№\s*([\w/-]+)',text):
        field = re.search(r'\b(количество|цена|срок|сумма|ассортимент|стоимость|предмет)\b',text[:m.start()])
        if field:
            yield Fact('specification',m[1],'',cid,scope=field[1]+scope(text),offset=m.start())
    for m in re.finditer(r'\bвалюта (?:договора|расчетов|платежа)\s*[:—-]?\s*('+CURRENCY+')',text):
        yield Fact('currency',currency(m[1]),'',cid,scope=scope(text),offset=m.start())
    # Split at sentence boundaries, preserving decimal numbers, dates and clause numbering.
    for segment in re.finditer(r'.+?(?:(?<!\d)\.(?=\s+[а-я])|[;\n]|$)',text):
        phrase = segment[0]
        lot = scope(phrase)
        if EXCEPTION.search(phrase):
            lot += ':исключение'
        date_ends=set()
        for m in DATE.finditer(phrase):
            date_ends.add(m.end())
            prefix = phrase[:m.start()]
            key = temporal_subject(prefix)
            if re.fullmatch(r'\s*(?:\d+[.)]\s+)?договор(?: поставки)?\s*(?:№\s*\S+\s*)?от\s*',prefix):
                key = 'signing'
            value = parse_date(m[0])
            if not key or not value or key!='signing' and re.search(r'(?:договор\w*|приказ\w*|счет\w*)\s*(?:№\s*\S+\s*)?от\s*$', prefix):
                continue
            if key!='signing' and re.search(r'(?:\bс|\bот|не ранее)\s*$',prefix):
                lot_date = lot+':начало'
            else:
                lot_date = lot
            yield Fact(key,value,'дата',cid,scope=lot_date,offset=segment.start()+m.start())
        for m in re.finditer(r'\bпол(?:года|угода)\b', phrase):
            key = temporal_subject(phrase[:m.start()])
            if key:
                yield Fact(key,'6','мес.',cid,event(phrase),lot,segment.start()+m.start())
        for m in MEASURE.finditer(phrase):
            # In «15 декабря 2026 года» the year is part of the date, even if the date is invalid.
            if m.end('n') in date_ends:
                continue
            prefix, suffix = phrase[:m.start()], phrase[m.end():]
            if heading and segment.start()>=heading.end() and not re.search(r'[.;]',text[heading.end():segment.start()]):
                prefix=heading[1]+' '+prefix
            position = segment.start()+m.start()
            value, unit = measure_value(number(m['n']),m['unit'])
            domain = lot
            trigger = ''
            if unit == '%':
                key = last(PCT_SUBJECT, prefix)
                if not key and re.search(r'до (?:начала )?(?:отгрузки|поставки|передачи|отправки)',phrase):
                    if re.search(r'(?:суммарн|совокупн)\w* (?:платеж|выплат)',phrase):
                        key='prepayments'
                    elif re.search(r'резервирован|обеспечительн|\bсбор\w*|\bвзнос\w*',phrase):
                        key='security'
                    else:
                        key='advance'
                if not key and re.search('предварительный платеж',prefix):
                    key = 'advance'
                if key=='penalty' and re.search(r'ограничен|предел|не может превышать',prefix):
                    key='cap'
                if key in {'penalty','fine','cap'}:
                    if re.search(r'(?:но )?не более\s*$',prefix) and '%' in prefix:
                        key = 'cap'
                    domain += party(phrase)
            elif unit in ('RUB','USD','EUR','CNY'):
                if re.search(r'\(\s*$',prefix) and re.search(CURRENCY,prefix):
                    continue
                if not TOTAL.search(prefix) or re.search(r'(?:ндс|в том числе|включая|за единицу)[^;]{0,40}$',prefix):
                    continue
                key = 'total'
                yield Fact('currency',unit,'',cid,scope=domain,offset=position)
            elif unit in ('шт.','кг','т','компл.'):
                key = 'quantity'
                subject = re.search(r'количество\s+([а-я]+)\b', prefix)
                if re.match(r'\s+из (?:общего|них)',suffix):
                    continue
                if subject and subject[1] not in ('товара','товаров','составляет','по','и'):
                    domain += subject[1]
                elif not re.search(r'количеств|всего|итого',prefix):
                    continue
            else:
                key = temporal_subject(prefix)
                if key=='delivery' and re.search(r'гаранти\w*.{0,80}(?:замененн|заменен)',prefix):
                    key='warranty'
                if not key and re.search(r'в течение\s*$',prefix):
                    action = SUBJECT.search(EVENT.sub('',suffix))
                    if action:
                        key = action.lastgroup
                trigger = event(suffix) or event(prefix)
                if re.search(r'не ранее\s*$',prefix):
                    domain += ':начало'
            if key:
                yield Fact(key,decimal_text(value),unit,cid,trigger,domain,position)


@lru_cache(maxsize=512)
def indexed_facts(clause_id,text):
    return tuple(clause_facts({'id':clause_id,'text':text}))


def facts(document):
    return [fact for p in document['clauses'] for fact in
            (indexed_facts(p['id'],p['text']) if len(p['text'])<=4000 else clause_facts(p))]


def reference(document, clause, offset=0):
    text = clause['text']
    start = min(max(0,offset-1000),max(0,len(text)-4000))
    return {'document_id':document['id'], 'clause_id':clause['id'], 'quote':text[start:start+4000]}


def conflicts(contract, extracted=None):
    """One pair per divergent value, without a quadratic list of repeated findings."""
    clauses = {p['id']:p for p in contract['clauses']}
    groups = defaultdict(dict)
    seen = set()
    extracted = facts(contract) if extracted is None else extracted
    advances = [f for f in extracted if f.key=='advance' and f.unit=='%' and not f.scope]
    balances = [f for f in extracted if f.key=='balance' and f.unit=='%' and not f.scope]
    if len(advances)==len(balances)==1:
        a,b = advances[0],balances[0]
        total = Decimal(a.value)+Decimal(b.value)
        if total!=100:
            yield dict(id='schedule',title='Доли платежей не дают 100%',category='на согласование',
                       explanation=f'Аванс {a.value}% и остаток {b.value}% в сумме дают {total}%. Проверьте наличие других платежей.',
                       contract=reference(contract,clauses[a.clause],a.offset),
                       evidence=[reference(contract,clauses[b.clause],b.offset)],
                       suggestion='Уточнить график оплаты, чтобы сумма долей по договору составляла 100%.')
    for fact in extracted:
        if ':исключение' in fact.scope:
            continue
        kind = 'дни' if fact.unit.endswith('дн.') else fact.unit
        group = groups[fact.key,kind,fact.event,fact.scope]
        marker = fact.value, fact.unit
        if marker in group:
            continue
        first = next(iter(group.values()),None)
        group[marker] = fact
        if first is None:
            continue
        uid = f'{fact.key}-conflict-{first.clause}-{fact.clause}'
        if uid in seen or first.clause==fact.clause and first.offset==fact.offset:
            continue
        seen.add(uid)
        left = reference(contract, clauses[first.clause],first.offset)
        right = reference(contract, clauses[fact.clause],fact.offset)
        label = LABELS[fact.key]
        note = f'В первом пункте указано «{first.display}», во втором — «{fact.display}». Сверьте, относятся ли они к одному обязательству.'
        if first.unit != fact.unit:
            note += ' Единицы времени различаются, автоматически пересчитывать срок нельзя.'
        yield dict(id=uid,title=label+' · разные условия в договоре', category='на согласование',
                   explanation=note, contract=left,evidence=[right],
                   suggestion='Уточнить, к какому обязательству относится каждый пункт. Для одного обязательства закрепить единое условие в обоих пунктах.')


def obligation_hints(clauses):
    """Navigation hints for complex clauses, never a proof of compliance."""
    hints={}
    for clause in clauses:
        if clause.get('partial'):
            continue
        text=clause['text'].lower().replace('ё','е')
        lot=scope(text)
        start=event(text)
        exception=EXCEPTION.search(text)
        if not (lot or start or exception or re.search(r'\b(?:засчитыва|возвраща|разреш|допуска|запрещ)',text)):
            continue
        # Do not infer the liable party from a mention in an indirect case.
        actors=set(re.findall(r'\b(?:поставщик|продавец|покупатель|заказчик)\b',text))
        info={'party':next(iter(actors)) if len(actors)==1 else '', 'scope':lot, 'event':start,
              'exception':bool(exception),'topics':sorted({x.key for x in clause_facts(clause)})}
        if any(info.values()):
            hints[clause['id']]={k:v for k,v in info.items() if v}
        if len(hints)>=30:
            break
    return hints


def clause_numbers(contract):
    labels = defaultdict(list)
    for p in contract['clauses']:
        m = re.match(r'^\s*(?:(?:п(?:ункт)?\.?|§)\s*)?(\d+(?:\.\d+)*)(?:[.)]|\s)\s*',p['text'],re.I)
        if m:
            labels[m[1]].append(p)
    return labels


def linked_clauses(contract):
    """Resolve a printed reference only when it has one unambiguous in-document target."""
    labels=clause_numbers(contract)
    result={}
    for clause in contract['clauses']:
        for m in re.finditer(r'(?:\bп(?:\.|ункт(?:у|ом|е|а)?)|§)\s*(\d+(?:\.\d+)*)\b',clause['text'],re.I):
            if re.match(r'\s+(?:(?:настоящего|этого)\s+)?(?:приложения|положения|спецификации|ГОСТ|статьи|регламента|инструкции|закона|правил)',clause['text'][m.end():],re.I):
                continue
            if len(labels[m[1]])==1:
                target=labels[m[1]][0]['id']
                if target!=clause['id']:
                    result.setdefault(clause['id'],{})[m[1]]=target
    return result


def unresolved_references(contract):
    """Only explicit internal references. Foreign standards have their own numbering."""
    labels=clause_numbers(contract)
    for clause in contract['clauses']:
        for m in re.finditer(r'\bп(?:\.|ункт(?:у|ом|е|а)?)\s*(\d+(?:\.\d+)*)\s+(?:настоящего|этого)\s+договора\b',
                             clause['text'],re.I):
            if len(labels[m[1]]) == 1:
                continue
            reason = 'Номер повторяется' if labels[m[1]] else 'Номер не найден'
            yield dict(id=f"reference-{clause['id']}-{m.start()}", title='Проверить ссылку на § '+m[1][:80],
                       category='нужны данные', contract=reference(contract,clause,m.start()),
                       explanation=reason+' в извлечённом тексте. Проверьте нумерацию и полноту документа.',
                       evidence=[],suggestion='Указать точный номер пункта и сверить ссылку с оригиналом.')
