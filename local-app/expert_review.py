"""Prepare a label-free review pack for a human. No model calls, no user database."""
import argparse
import csv
import json
from pathlib import Path
import tempfile

from benchmark import MANIFESTS, cases, source, default_documents, Store, parse_document

FIELDS = ('Дело', 'Карточка', 'Тема', 'Категория', 'Пункт', 'Основания',
          'Решение', 'Категория верна', 'Основания верны', 'Пропущено', 'Комментарий')


TOPICS = dict(acceptance='Приёмка', advance='Аванс', delivery='Поставка', payment='Оплата',
              schedule='График выплат', supplier='Поставщик', total='Сумма и спецификация',
              vat='НДС', warranty='Гарантия', written='Сумма прописью', account='Счёт',
              address='Адрес', cap='Предел ответственности', penalty='Неустойка',
              signing='Дата подписания', validity='Срок действия', packaging='Возврат тары',
              language='Язык документации', accompany='Передача документов', carrier='Перевозчик',
              obligation='Иные обязанности', change='Изменение цены', missing='Уточнение',
              **{'spec-row':'Строка спецификации','spec-sum':'Итог спецификации'})


def topic_label(key):
    topic = key.removesuffix('-conflict')
    if topic.split('-p')[0] in ('packaging','language','accompany','carrier'):
        topic=topic.split('-p')[0]
    return TOPICS.get(topic, topic) + (' · противоречие' if key.endswith('-conflict') else '')


def worksheets(batch):
    for case in batch:
        for index, item in enumerate(case['observed'], 1):
            values = [case['case'], str(index), topic_label(item['topic']), item['category'],
                      item['anchor'], ', '.join(item['refs'])]
            yield [str(v) if not str(v).lstrip().startswith(('=', '+', '-', '@')) else "'"+str(v)
                   for v in values] + ['']*5
        yield [case['case'], 'Итог'] + ['']*9


def grade(batch, rows):
    counts = dict(cases=0, cards=0, rejected=0, wrong_categories=0, wrong_refs=0,
                  with_refs=0, missed=0, corrected=0, false_positives=0, other_rejections=0, unspecified=0)
    expected = {(r[0], r[1]): r[:6] for r in worksheets(batch)}
    for row in rows:
        key = tuple(row[:2])
        if len(row) != len(FIELDS) or expected.pop(key, None) != row[:6]:
            raise ValueError(f'Проверьте первые шесть столбцов и повторы строк {key}')
        decision, category, ref, missed = [s.strip().lower() for s in row[6:10]]
        if row[1] == 'Итог':
            if not missed.isdecimal():
                raise ValueError(f'{row[0]} — в строке «Итог» укажите число пропусков, включая ноль.')
            counts['cases'] += 1
            counts['missed'] += int(missed)
            continue
        if (decision not in ('принять', 'исправить', 'ошибка', 'иная причина', 'отклонить') or category not in ('да', 'нет')
                or ref not in (('да', 'нет') if row[5] else ('',))):
            raise ValueError(f'{key} — заполните решение, оценку категории и имеющихся оснований.')
        counts['cards'] += 1
        counts['rejected'] += decision in ('отклонить','ошибка','иная причина')
        counts['corrected'] += decision == 'исправить'
        counts['false_positives'] += decision == 'ошибка'
        counts['other_rejections'] += decision == 'иная причина'
        counts['unspecified'] += decision == 'отклонить'
        counts['wrong_categories'] += category == 'нет'
        counts['wrong_refs'] += ref == 'нет'
        counts['with_refs'] += bool(row[5])
    if expected:
        raise ValueError('Не все дела и карточки оценены')
    for name, count, base in [('rejection_rate', 'rejected', 'cards'),
                               ('category_error_rate', 'wrong_categories', 'cards'),
                               ('reference_error_rate', 'wrong_refs', 'with_refs')]:
        counts[name] = round(counts[count]/counts[base], 4) if counts[base] else None
    counts['false_positive_rate'] = (round(counts['false_positives']/counts['cards'],4)
                                     if counts['cards'] and not counts['unspecified'] else None)
    return counts


def prepare(root, split, batch):
    index = {x['id']: x for x in cases(split)}
    if len(set(r['case'] for r in batch)) != len(batch):
        raise ValueError('Выберите один прогон без повторов')
    root.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        base = default_documents(Store(tmp))
        for row in batch:
            item = index[row['case']]
            kit = dict(base)
            kit['contract'] = parse_document(item['file'], source(split, item), 'contract')
            if item.get('spec'):
                kit['specification'] = parse_document('Состав.txt', item['spec'].encode(), 'specification')
            if item.get('policy_append'):
                policy = kit['policy']['text']+'\n'+item['policy_append']
                kit['policy'] = parse_document('Правила.txt', policy.encode(), 'policy')
            parts = []
            for role, doc in kit.items():
                parts.append(f"{role} · {doc['name']}")
                parts.extend(f"{c['id']}  {c['text']}" for c in doc['clauses'])
                parts.append('')
            parts.append('Результат проверки · '+row['status'])
            for n, note in enumerate(row.get('explanations',[]),1):
                parts.extend([f"{n}. {note['title']}",note['explanation'],note.get('suggestion',''),''])
            for r in row.get('matrix_rows',[]):
                parts.append(f"{r['id']}  {r['status']}  {r.get('anchor') or '—'}  {r['explanation']}")
            (root/(item['id']+'.txt')).write_text('\n'.join(parts), 'utf-8-sig')
    with (root/'Оценка.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(FIELDS)
        writer.writerows(worksheets(batch))
    (root/'Инструкция.txt').write_text(
        'Сначала прочитайте файлы дел и составьте перечень замечаний по каждому договору.\n'
        'Затем откройте Оценка.csv. Оставьте первые шесть столбцов без изменений.\n'
        'Укажите решение по каждой карточке. «Принять» — включили без правок. «Исправить» — включили с изменениями.\n'
        '«Ошибка» — отклонили как ошибочную. «Иная причина» — отклонили по другой причине, поясните в комментарии.\n'
        'Отдельно оцените верность категории, впишите «да» или «нет».\n'
        'Если есть основания, проверьте все ссылки и укажите «да» или «нет». Если нет, оставьте поле пустым.\n'
        'В строке «Итог» укажите число пропущенных замечаний, в том числе 0. Комментарий по желанию.\n'
        'Сохраните CSV в UTF-8 с разделителем «точка с запятой». Названия тем служат пояснением к цитатам.\n'
        'В файле дела вслед за документами приведены обоснование, предложение и выводы матрицы при их наличии.\n',
        'utf-8-sig')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('results', type=Path)
    parser.add_argument('--split', choices=sorted(MANIFESTS), default='control')
    parser.add_argument('--folder', type=Path, default=Path('reports/local-expert'))
    parser.add_argument('--grade', action='store_true')
    args = parser.parse_args()
    batch = json.loads(args.results.read_text('utf8'))
    if args.grade:
        with (args.folder/'Оценка.csv').open(encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f, delimiter=';')
            if next(reader) != list(FIELDS):
                parser.error('Заголовок не совпадает. Проверьте разделитель.')
            print(json.dumps(grade(batch, reader), ensure_ascii=False, indent=2))
    else:
        prepare(args.folder, args.split, batch)
