"""Выгрузка сводных показателей, динамики и кандидатов для аудитора."""
import csv
from io import StringIO

from domain import LABELS


def export(a, cfg, history):
    stream = StringIO()
    writer = csv.writer(stream, delimiter=';')

    def row(*values):
        # Защита от выполнения формул при открытии выгрузки в редакторе таблиц.
        def clean(x):
            if isinstance(x, float):
                return f'{x:.12f}'.rstrip('0').rstrip('.').replace('.', ',')
            if isinstance(x, str) and x.lstrip().startswith(('=', '+', '-', '@')):
                return "'" + x
            return x
        writer.writerow([clean(x) for x in values])

    row('Показатель', 'Значение')
    row('Автор проекта', 'Сакалов Ислам Могомедович')
    row('Группа', 'ИД24-1у')
    for title, field in [('Индекс', 'index'), ('Активных файлов', 'count'), ('Байт', 'size'),
                         ('Дубликаты, %', 'duplicate_pct'), ('Резервные, %', 'backup_pct'),
                         ('Производные, %', 'derived_pct'), ('Коэффициент сжатия', 'compression'),
                         ('Нет обращений, %', 'dark_pct'), ('Истёк срок, %', 'expired_pct'),
                         ('Средний возраст, сут.', 'avg_age'), ('Максимальный, сут.', 'max_age'),
                         ('Пропуски, %', 'missing_pct'), ('Ошибка проверки, %', 'invalid_pct'),
                         ('Противоречия, %', 'anomaly_pct'), ('Прогноз индекса', 'projected_index')]:
        row(title, a[field])
    for key, label in LABELS.items():
        row(label + ', %', a['risks'][key])
    for key in ('days', 'tariff', 'target', 'limit', 'budget_gb', 'rub_gb', 'kwh_gb'):
        row(key, cfg[key])
    for key, value in cfg['retention'].items():
        row('Срок, дни · ' + key, value)
    for key in ('by_category', 'by_department', 'by_kind'):
        for name, value in a[key].items():
            row(name + ', байт', value)
    row('Хранение', 'Байт', '₽/мес.', 'кВт·ч/мес.')
    for key in ('storage', 'redundant', 'stale', 'waste', 'savings'):
        row(key, *(a[key][k] for k in ('size', 'rub', 'kwh')))
    e = a['energy']
    for key, value in e.items():
        if key != 'daily':
            row(key, value)
    row('Дата', 'ИТ', 'Охлаждение', 'Прочее', 'Всего, кВт·ч', 'PUE', 'Рубли')
    for d in e['daily']:
        row(*(d[k] for k in ('date', 'it', 'cooling', 'other', 'total', 'pue', 'cost')))
    row('Кандидат', 'Причины', 'Байт', 'Предложение')
    for c in a['candidates']:
        row(c['name'], c['reason'], c['size'], c['action'])
    for tip in a['tips']:
        row(tip)
    row('Время МСК', 'Объём, байт', 'Индекс', *LABELS.values())
    for h in history:
        row(h['at'], h['size'], h['index'], *(h[k] for k in LABELS))
    return stream.getvalue().encode('utf-8-sig')
