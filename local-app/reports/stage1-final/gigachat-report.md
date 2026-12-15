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
  "precision": 0.75,
  "recall": 1.0,
  "f1": 0.8571,
  "category_accuracy_on_matched": 1.0,
  "failed_cases": 1,
  "interrupted_cases": 0
}
```

## Разбор ошибок (1 из 1)

### hard-paraphrase

Статус: completed

Ожидалось: {"delivery": "нарушение"}
Зачтено: {"acceptance": "нарушение", "delivery": "нарушение"}

Лишние: acceptance

Вызовы: check_numbers → lookup_supplier → llm → finish_review
