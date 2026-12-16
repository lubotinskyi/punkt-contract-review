import pytest
from app.documents import parse_document, validate_result
from app.terms import conflicts, number
from app.agent import demo_result, Toolkit
from app.storage import Store


def doc(text, role='contract'):
    return parse_document('file.txt', text.encode(), role)


@pytest.mark.parametrize('word,value', [
    ('двадцать один', 21), ('тридцати пяти', 35), ('четыреста тысяч', 400000),
    ('один миллион сто двадцать три тысячи девятьсот восемь', 1123908),
    ('1 002 345,76', '1002345.76'), ('двадцать пятый', 25),
])
def test_numbers(word, value):
    assert str(number(word)) == str(value)


@pytest.mark.parametrize('key,first,second', [
    ('delivery','Поставка до 15 декабря 2026 года.', 'Товар передаётся до 21.12.2026.'),
    ('delivery','Дата поставки 2026-03-03.', 'Поставить оборудование 04/03/2026.'),
    ('delivery','Срок поставки тридцать календарных дней со дня подписания.', 'Отгрузка через 45 календарных дней с даты заключения.'),
    ('payment','Оплатить не позднее 01.11.2026.', 'Оплата до 05.11.2026.'),
    ('payment','Оплата в течение 10 рабочих дней после приёмки.', 'Срок оплаты 15 рабочих дней после приемки.'),
    ('signing','Договор заключён 1 января 2026 года.', 'Дата заключения договора 03.01.2026.'),
    ('validity','Договор действует до 31.12.2026.', 'Срок действия договора до 30 июня 2027 г.'),
    ('warranty','Гарантия полгода.', 'Гарантийный срок один год.'),
    ('advance','Предоплата составляет пятьдесят процентов.', 'Аванс 20%.'),
    ('total','Сумма договора 100 000 руб.', 'Общая стоимость договора 120000 рублей.'),
    ('currency','Цена договора 100 000 руб.', 'Валюта договора — евро.'),
    ('quantity','Общее количество 10 шт.', 'Количество товара составляет 11 единиц.'),
    ('penalty','Неустойка поставщика 0,1% в день.', 'Пени поставщика 0,25% в день.'),
    ('cap','Предел ответственности поставщика 10%.', 'Предел ответственности поставщика 15%.'),
    ('inn','ИНН поставщика 7707083893.', 'Поставщик, ИНН 7707083894.'),
    ('account','Расчётный счёт поставщика 40702810000000000001.', 'Р/с поставщика 40702810000000000002.'),
    ('address','Адрес поставки: г. Москва, ул. Лесная, д. 4.', 'Место доставки: г. Москва, ул. Лесная, д. 5.'),
    ('specification','Количество указано в спецификации № 2.', 'Количество указано в спецификации № 3.'),
    ('acceptance','Приёмка в течение 5 рабочих дней.', 'Проверка качества в течение 8 рабочих дней.'),
])
def test_conflicting_terms(key, first, second):
    issues = list(conflicts(doc(f'1. {first}\n2. {second}')))
    assert [issue['id'] for issue in issues] == [f'{key}-conflict-p1-p2']
    assert issues[0]['contract']['quote'] == '1. ' + first
    assert issues[0]['evidence'][0]['quote'] == '2. ' + second


@pytest.mark.parametrize('first,second', [
    ('Первая партия: поставка до 15.12.2026.', 'Вторая партия: поставка до 22.12.2026.'),
    ('Срок поставки 1-й партии 5 дней.', 'Срок поставки партии № 2 — 8 дней.'),
    ('Поставка до 15.12.2026.', 'Оплата до 25.12.2026.'),
    ('Поставка со склада 1 марта 2026 г.', 'Поставка 01.03.2026.'),
    ('Поставка до 31.02.2026.', 'Поставка до 25.02.2026.'),
    ('Срок поставки 30 дней от подписания договора.', 'Поставка через 15 дней после оплаты.'),
    ('Поставка в течение 20 дней.', 'В порядке исключения поставка через 25 дней.'),
    ('Предоплата составляет 40%.','Окончательная оплата составляет 60%.'),
    ('Пени покупателя 0,1% в день.', 'Пени поставщика 0,2% в день.'),
    ('Поставщик, ИНН 7707083893.', 'Покупатель, ИНН 7707083894.'),
    ('Гарантия один год.', 'Гарантийный срок 12 месяцев.'),
    ('Стоимость договора 230 000,00 руб.', 'Стоимость договора 230000 руб.'),
    ('Отгрузка 5 мая 2027 г.', 'Поставка 2027-05-05.'),
    ('Поставка в течение 30 дней с даты подписания.', 'Поставка через тридцать дней с даты заключения договора.'),
    ('Неустойка 0,1% в день, не более 10%.', 'Пени 0,1% в день, не более 10%.'),
    ('Количество мониторов 3 шт.', 'Количество принтеров 5 шт.'),
    ('Адрес поставки: Москва, Лесная, 2.', 'Юридический адрес: Москва, Лесная, 1.'),
    ('Цена товара 500 руб.', 'Сумма договора 15000 руб.'),
    ('Спецификация № 1 к договору.', 'Спецификация № 2 к договору.'),
])
def test_not_conflicts(first, second):
    assert not list(conflicts(doc(f'1. {first}\n2. {second}')))


def test_internal_citations_cannot_be_forged(tmp_path):
    store = Store(tmp_path)
    ids = {role + '_id':store.put_document(doc(text,role))['id'] for role,text in [
        ('contract', 'Дата оплаты 15.04.2027.\nОплатить до 10.04.2027.\nАдрес поставки Москва.'),
        ('policy','Оплата по счёту.'), ('template','Договор поставки.')]}
    kit = Toolkit(store,ids)
    result = demo_result(kit)
    assert len(result.findings) == 1
    assert validate_result(result,kit.docs,kit.contract)['valid']
    result.findings[0].evidence[0].clause_id = 'p3'
    result.findings[0].evidence[0].quote = 'Адрес поставки Москва.'
    assert not validate_result(result,kit.docs,kit.contract)['valid']


def test_reference_does_not_mix_external_numbering():
    from app.terms import unresolved_references
    text = '1. Поставка по п. 2 настоящего договора.\n2. Сроки по п. 3.1 настоящего договора.\n3. См. п. 12 Положения.'
    issues = list(unresolved_references(doc(text)))
    assert len(issues)==1 and '3.1' in issues[0]['title']


def test_signing_heading_and_date():
    issues = list(conflicts(doc('Договор поставки № 18 от 01.03.2027\nДата подписания договора 10 марта 2027 г.')))
    assert [i['id'] for i in issues]==['signing-conflict-p1-p2']


def test_deferred_subject_and_long_paragraph():
    long = 'Текст. '*850
    issues = list(conflicts(doc(long+'В течение пяти рабочих дней покупатель оплачивает товар.\nОплата через десять рабочих дней.')))
    assert len(issues)==1 and 'пяти рабочих дней' in issues[0]['contract']['quote']
    assert len(issues[0]['contract']['quote'])<=4000


def test_distinct_mentions_in_one_paragraph():
    result=list(conflicts(doc('Срок поставки до 10.02.2027. Поставка до 20.02.2027.')))
    assert len(result)==1 and '20.02.2027' in result[0]['explanation']


@pytest.mark.parametrize('clause,expected',[
    ('Поставка до 15 декабря 2026 года.',[('delivery','2026-12-15','дата')]),
    ('Оплата до «07» апреля 2027 года.',[('payment','2027-04-07','дата')]),
    ('Гарантия до 1 марта 2028 года.',[('warranty','2028-03-01','дата')]),
    ('Гарантия два года с 12 июня 2027 года.',[('warranty','2027-06-12','дата'),('warranty','24','мес.')]),
    ('Поставка до 31 февраля 2027 года.',[]),
    ('Срок поставки до 15 декабря 2026 года в течение 12 дней с даты заключения.',
     [('delivery','2026-12-15','дата'),('delivery','12','дн.')]),
])
def test_calendar_year_is_not_a_duration(clause,expected):
    from app.terms import facts
    assert [(f.key,f.value,f.unit) for f in facts(doc(clause))]==expected


def test_two_dates_example_preserves_both_sources_and_no_spurious_duration(tmp_path):
    from pathlib import Path
    from app.agent import run_review
    from benchmark import default_documents
    store=Store(tmp_path)
    docs=default_documents(store)
    sample=Path(__file__).resolve().parents[1]/'defense/two-dates.txt'
    docs['contract']=store.put_document(doc(sample.read_text('utf8')))
    data={('supplier' if k=='suppliers' else k)+'_id':d['id'] for k,d in docs.items()}
    job=store.create(dict(data,mode='demo',model='',title='Две даты',max_steps=8,max_tokens=36000))
    run_review(store,None,job['id'])
    saved=store.task(job['id'])
    assert saved['status']=='completed'
    [item]=saved['result']['findings']
    assert item['category']=='на согласование'
    assert item['contract']['quote']=='2. Поставка до 15 декабря 2026 года.'
    assert item['evidence'][0]['quote']=='8. Срок поставки до 21.12.2026.'
