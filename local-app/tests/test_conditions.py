from types import SimpleNamespace
import pytest
from app.agent import demo_result
from app.documents import lookup_supplier, numeric_checks, parse_document, validate_result


def doc(text,role):
    return parse_document(role+'.txt',text.encode(),role)


def report(contract,policy='Правила закупки',spec=None,suppliers=None):
    kit=SimpleNamespace(contract=doc(contract,'contract'), policy=doc(policy,'policy'),
                        template=doc('Договор поставки','template'),
                        spec=doc(spec,'specification') if spec else None,
                        suppliers=doc(suppliers,'suppliers') if suppliers else None)
    review=demo_result(kit)
    docs={d['id']:d for d in vars(kit).values() if d}
    assert validate_result(review,docs,kit.contract)['valid']
    assert len(review.findings)==len({f.id for f in review.findings})
    return {f.id:f for f in review.findings}


@pytest.mark.parametrize('key,contract,rule',[
    ('advance','Предоплата составляет пятьдесят процентов.', 'Аванс не более 20%.'),
    ('advance','До отгрузки перечисляется 40% цены.', 'Аванс не более 20%.'),
    ('security','Обеспечительный платёж 30%.', 'Обеспечительный платёж не более 10%.'),
    ('warranty','Гарантия полгода со дня приёмки.', 'Гарантия минимум 12 месяцев со дня приемки.'),
    ('delivery','Поставка в течение сорока пяти календарных дней от подписания.', 'Срок поставки максимум 30 календарных дней с даты заключения.'),
    ('payment','Постоплата в течение сорока рабочих дней после приёмки.', 'Срок оплаты не более 15 рабочих дней после приёмки.'),
    ('acceptance','Приёмка в течение 10 рабочих дней.', 'Приёмка не более 5 рабочих дней.'),
    ('termination','Уведомление о расторжении за 3 дня.', 'Уведомление о расторжении не менее чем за 10 дней.'),
    ('penalty','Неустойка поставщика 0,02% в день.', 'Неустойка поставщика не менее 0,1% в день.'),
    ('cap','Предел ответственности 5%.','Предел ответственности не менее 10%.'),
    ('fine','Штраф 20%.','Штраф не более 5%.'),
    ('change','Поставщик вправе в одностороннем порядке изменить цену.', 'Одностороннее изменение цены запрещено.'),
])
def test_conditions(key,contract,rule):
    f=report(contract,rule)[key]
    assert f.category=='нарушение' and f.contract.quote==contract and f.evidence[0].quote==rule


def test_security_payment_is_not_advance():
    assert not report('Обеспечительный платёж 40%.','Предоплата не более 20%.')
    assert not report('Одностороннее изменение цены не допускается.','Одностороннее изменение цены запрещено.')


def test_different_events():
    check=numeric_checks(doc('Поставка 25 календарных дней от оплаты.','contract'),
                         doc('Поставка не более 30 календарных дней с даты подписания.','policy'))[0]
    assert check['status']=='unresolved' and 'событ' in check['reason']


def test_currency_and_specification():
    items=report('Сумма договора 1000 евро.\nКоличество 12 шт.\nПоставка 20 календарных дней.',
        spec='Итого 1000 руб.\nКоличество 10 шт.\nПоставка 15 календарных дней.')
    assert {'currency','spec-quantity','spec-delivery'}==set(items)
    assert 'EUR' in items['currency'].explanation and 'RUB' in items['currency'].explanation


def test_contract_written_amount_and_tax():
    issues=report('Общая стоимость 120000 (сто тридцать тысяч) рублей, в том числе НДС 20% — 24000 рублей.')
    assert set(issues)=={'written-p1','vat-p1'}
    assert '20000' in issues['vat-p1'].explanation
    assert not report('Цена договора 120000 (сто двадцать тысяч) руб., включая НДС 20% — 20000 руб.')
    assert not report('Цена договора 100000 руб. без НДС.')


def test_mixed_payments():
    issues=report('Аванс 20%.\nОкончательный платёж 90%.')
    assert '110%' in issues['schedule'].explanation
    assert '90%' in issues['schedule'].evidence[0].quote
    assert not report('Аванс 20%.\nОбеспечительный платёж 15%.\nОстаток 80%.')


def test_spec_table_rounding():
    rows='Наименование | Количество | Цена, руб. | Сумма, руб.\nА | 2 | 10,55 | 21,10\nБ | 3 | 2 | 6'
    assert not report('Сумма договора 27,10 руб.',spec=rows+'\nИтого: 27,10 руб.')
    issues=report('Сумма договора 27,10 руб.',spec=rows.replace('21,10','20,10')+'\nИтого: 27,10 руб.')
    assert 'spec-row-p2' in issues and '21.10' in issues['spec-row-p2'].explanation
    issues=report('Сумма договора 21,10 руб.',spec=rows+'\nИтого: 21,10 руб.')
    assert 'spec-sum' in issues and '27.10' in issues['spec-sum'].explanation


def test_supplier_identity():
    directory='ИНН;Наименование;КПП\n7707083893;Поставщик;770701001'
    text='Покупатель, ИНН 7707083894.\nПоставщик, ИНН 7707083893, КПП 770702003.'
    found=lookup_supplier(doc(text,'contract'),doc(directory,'suppliers'))
    assert found['status']=='mismatch'
    assert 'КПП' in report(text,suppliers=directory)['supplier'].explanation
    assert not report(text.replace('770702003','770701001'),suppliers=directory)
    assert 'supplier' in report('Поставщик, ИНН 12345.',suppliers=directory)


def test_product_adjectives_and_instalment_dates():
    rows=report('Покупатель оплачивает поставленный товар в течение 15 банковских дней после отгрузки.\n'
                'Предоплата. Покупатель перечисляет 20% стоимости в течение 5 рабочих дней после подписания.\n'
                'Гарантия на поставляемый товар составляет полгода со дня приёмки.',
                'Срок оплаты не более 30 календарных дней после приёмки.\nГарантия не менее 12 месяцев со дня приемки.')
    assert set(rows)=={'warranty','payment'}
    assert rows['payment'].category=='нужны данные'


def test_conditional_extra_charge_and_partial_quantity():
    issues=report('Наименование, количество и цена в спецификации № 1. Две единицы из общего количества требуют настройки.\n'
                  'Покупатель уплачивает 18 000 руб. за настройку. Настройка обязательна и отдельно не указана.',
                  spec='Количество 10 шт.\nИтого 400 000 руб.')
    assert set(issues)=={'extra-cost-p2'}
    assert '418000' in issues['extra-cost-p2'].explanation


def test_preliminary_payment_with_setoff():
    rows=report('Предоплата. Покупатель перечисляет 20% стоимости товара.\n'
                'До отправки покупатель перечисляет 10% за резервирование. Этот платёж засчитывается в цену.',
                'Предоплата не более 20%.')
    assert set(rows)=={'prepayment-p2'}
    assert '30%' in rows['prepayment-p2'].explanation and rows['prepayment-p2'].category=='на согласование'
