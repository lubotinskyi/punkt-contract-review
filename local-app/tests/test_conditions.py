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


DELIVERY_BOUND='Поставка не более 30 календарных дней с даты подписания договора.'


@pytest.mark.parametrize('day, expected', [('02.03.2027',False),('03.03.2027',True)])
def test_calendar_deadline_against_signed_contract(day,expected):
    text=f'Дата подписания договора 31.01.2027.\nТовар передаётся до {day}.'
    issues=report(text,DELIVERY_BOUND)
    assert bool(issues)==expected
    if expected:
        assert issues['delivery'].category=='нарушение'
        assert '31.01.2027' in issues['delivery'].explanation
        assert '31 кал.' in issues['delivery'].explanation


def test_separate_lots_one_missing_date_request():
    text='Поставка 30 календарных дней с даты подписания договора.\nПервая партия поставляется до 10.02.2027.\nВторая партия поставляется до 15.02.2027.'
    issues=report(text,DELIVERY_BOUND)
    assert len(issues)==1
    request=next(iter(issues.values()))
    assert request.category=='нужны данные' and 'дату подписания' in request.suggestion.lower()
    assert '10.02.2027' in request.explanation and '15.02.2027' in request.explanation
    assert not report('Дата подписания договора 20.01.2027.\n'+text,DELIVERY_BOUND)


def test_no_calendar_conversion_for_ambiguous_dates_workdays_or_other_events():
    text='Дата подписания 10.01.2027.\nПередача товара до 16.02.2027.'
    for rule in [DELIVERY_BOUND.replace('календарных','рабочих'),DELIVERY_BOUND.replace('с даты подписания договора','после оплаты')]:
        assert report(text,rule)['delivery'].category=='нужны данные'
    ambiguous=report('Договор поставки от 18.01.2027.\n'+text,DELIVERY_BOUND)
    assert ambiguous['delivery'].category=='нужны данные'
    assert any(k.startswith('signing-conflict') for k in ambiguous)


def test_negative_calendar_difference_never_matches_positive_limit():
    result=report('Договор подписан 10.06.2026.\nПоставка до 30.05.2026.',DELIVERY_BOUND)
    assert result['delivery'].category=='нужны данные'
    assert 'раньше' in result['delivery'].explanation



@pytest.mark.parametrize('obligation, conflict, compliant', [
    ('Поставщик должен передать паспорт изделия вместе с оборудованием.',
     'Паспорт изделия выдаётся исключительно по запросу заказчика.',
     'Паспорт поставляется с товаром. Дубликат паспорта выдаётся только по запросу.'),
    ('Поставщик обязан предоставить инструкцию по эксплуатации на русском языке.',
     'Руководство по эксплуатации передаётся только на немецком языке.',
     'Предоставляется инструкция на русском и немецком языках.'),
    ('Вывоз тары должен осуществляться за счёт поставщика.',
     'Расходы на вывоз тары несёт заказчик.',
     'Поставщик оплачивает возврат тары.'),
    ('Привлечение стороннего перевозчика без согласия покупателя запрещено.',
     'Поставщик может привлечь перевозчика без согласия покупателя.',
     'Поставщик не вправе привлечь перевозчика без согласия покупателя.'),
])
def test_direct_obligations_require_both_explicit_conditions(obligation,conflict,compliant):
    f=list(report(conflict,obligation).values())
    assert len(f)==1 and f[0].category=='нарушение'
    assert f[0].evidence[0].quote==obligation and f[0].contract.quote==conflict
    assert not report(compliant,obligation)
    assert not report(conflict, 'Стороны согласуют условия передачи.')


def test_no_obligation_claim_for_optional_or_conditional_language():
    assert not report('Инструкция только на английском языке.',
                      'Желательно передать инструкцию на русском языке.')
    assert not report('Сертификат выдаётся только по запросу.',
                      'Поставщик обязан передать сертификат с товаром, если поступил запрос.')
    assert not report('Возврат тары оплачивает покупатель.',
                      'Покупатель обязан вернуть тару поставщику за свой счёт.')
    assert not report('Поставщик вправе привлекать перевозчика без согласия покупателя.',
                      'Не допускается привлекать стороннего перевозчика без согласия поставщика.')



def test_language_and_delivery_are_separate_obligations_in_one_rule():
    rule='Поставщик обязан предоставить инструкцию на русском языке при отгрузке.'
    findings=report('Инструкция только на английском языке.\nИнструкция выдаётся исключительно по запросу.',rule)
    assert {k.split('-')[0] for k in findings}=={'language','accompany'}
    assert {f.contract.clause_id for f in findings.values()}=={'p1','p2'}
    assert all(f.evidence[0].quote==rule for f in findings.values())


@pytest.mark.parametrize('clause,charged',[
    ('Обязательная пусконаладка стоимостью 12 000 рублей оплачивается сверх общей стоимости договора.',True),
    ('Стоимость обязательной установки 12 000 рублей входит в цену, отдельно не оплачивается.',False),
    ('Обязательная перевозка 12 000 рублей не оплачивается сверх общей стоимости.',False),
    ('Монтаж не обязателен и по запросу оплачивается отдельно в размере 12 000 рублей.',False),
    ('Покупатель отдельно оплачивает обязательные работы за 12 000 руб.',True),
])
def test_mandatory_charge_with_stated_total(clause,charged):
    issues=report('Общая стоимость договора 400000 руб.\n'+clause,spec='Итого 400000 руб.')
    assert ('extra-cost-p2' in issues)==charged
    if charged:
        assert '412000' in issues['extra-cost-p2'].explanation


@pytest.mark.parametrize('text,flag',[
    ('До отгрузки дополнительно вносится сбор 8% цены договора. Сбор засчитывается в цену.',True),
    ('До передачи товара покупатель дополнительно перечисляет невозвратный сбор 8% цены договора. Сумма засчитывается в оплату товара.',True),
    ('До отправки вносится обеспечительный платёж 8%. Сумма не засчитывается в оплату и возвращается.',False),
    ('До отгрузки вносится платёж за резервирование 8%. В счёт оплаты не засчитывается.',False),
])
def test_aggregate_payment_limit_and_refund(text,flag):
    contract='Аванс 20%.\n'+text
    policy='Аванс не более 20%.\nСуммарные платежи до передачи товара, засчитываемые в цену, свыше 20% допускаются только по согласованию.'
    items=report(contract,policy)
    assert set(items)==({'prepayment-p2'} if flag else set())
    if flag:
        assert items['prepayment-p2'].evidence[0].clause_id=='p2'
        assert '28%' in items['prepayment-p2'].explanation
