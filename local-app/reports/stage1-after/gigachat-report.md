# Оценка проверки договоров

Режим: **gigachat**. Набор: test.

Прерванные проверки не получают зачёт за частичный результат. Эталоны синтетические.

Числовой суффикс экземпляра (например advance-1) допускается. Сопоставление: стабильный id типа отклонения (delivery/payment/advance/warranty/total/acceptance) и эталонная категория. Этот словарь задан в инструкции агента. Для произвольных новых видов отклонений требуется расширить разметку. Автоматическое сопоставление не заменяет экспертную сверку.

```json
{
  "mode": "gigachat",
  "model": "GigaChat-3-Ultra",
  "split": "test",
  "cases": 3,
  "precision": 0.4286,
  "recall": 1.0,
  "f1": 0.6,
  "category_accuracy_on_matched": 0.6667,
  "failed_cases": 3,
  "interrupted_cases": 0
}
```

## Разбор ошибок (3 из 3)

### hard-paraphrase

Статус: completed

Ожидалось: {"delivery": "нарушение"}
Зачтено: {"acceptance": "на согласование", "delivery": "нарушение", "delivery-2": "на согласование"}

- Порядок приёмки по количеству — Срок приёмки указан, но порядок приёмки по количеству не детализирован.
- Порядок приёмки по качеству — Срок приёмки указан, но порядок приёмки по качеству не детализирован.
Лишние: acceptance, delivery-2

Вызовы: check_numbers → lookup_supplier → llm → finish_review

### hard-missing-acceptance

Статус: completed

Ожидалось: {"acceptance": "нарушение"}
Зачтено: {"acceptance": "нарушение", "penalty": "на согласование"}

Лишние: penalty

Вызовы: check_numbers → lookup_supplier → llm → finish_review

### hard-written-percent

Статус: completed

Ожидалось: {"advance": "на согласование"}
Зачтено: {"acceptance": "нарушение", "advance": "нарушение"}

Лишние: acceptance
Неверная категория: advance

Вызовы: check_numbers → lookup_supplier → llm → finish_review
