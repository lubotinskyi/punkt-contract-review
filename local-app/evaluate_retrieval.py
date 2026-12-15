"""Small diagnostic set, separate from the independent release evaluation."""
from pathlib import Path
from types import SimpleNamespace
from time import perf_counter

from app.documents import parse_document
from app.rule_checks import policy_rules
from app.retrieval import alignment, vectors

CASES = [
    ('p3','Поставщик обязан передать товар не позднее тридцати суток после подписания.'),
    ('p3','Оборудование отгружается на 45-й день.'),
    ('p4','Покупатель перечисляет деньги в течение двух недель после получения продукции.'),
    ('p4','Окончательный расчёт производится через 15 дней после приёмки.'),
    ('p5','До отгрузки покупатель перечисляет 40% цены товара.'),
    ('p5','Авансовый платёж составляет половину цены.'),
    ('p6','Гарантийный период составляет один год.'),
    ('p6','Продавец устраняет дефекты за свой счёт в течение года.'),
    ('p7','Итоговая цена партии равна 400 000 руб.'),
    ('p7','Общая стоимость договора определяется приложением.'),
    ('p8-quality','Покупатель проверяет качество продукции на складе.'),
    ('p8-quantity','При получении пересчитывают количество мест.'),
    ('p9','ИНН поставщика 7707083893.'),
    ('p9','Данные контрагента проверяются по реестру.'),
    ('p10','Стороны различают календарные и рабочие дни.'),
    ('p10','Начальный момент исчисления срока требует уточнения.'),
]

if __name__ == '__main__':
    base = Path(__file__).parent / 'examples'
    def read(name, role):
        return parse_document(name, (base/name).read_bytes(),role)
    rules = policy_rules(SimpleNamespace(policy=read('Положение.txt','policy')))
    template = read('Типовая форма.txt','template')
    contract = parse_document('probe.txt','\n'.join(t for _,t in CASES).encode(),'contract')
    for hybrid in (False,True,True):
        start = perf_counter()
        links = alignment(contract,template,rules,hybrid)
        first = top2 = 0
        for (expected, text), item in zip(CASES,links['by_clause'].values()):
            first += item['rules'][:1]==[expected]
            top2 += expected in item['rules']
            if expected not in item['rules']:
                print(expected, text, item['rules'])
        print(links['method'], first, top2, len(CASES), round(perf_counter()-start,3), vectors.cache_info())
