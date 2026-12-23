"""Оценка активного каталога и суточных измерений одного ЦОД."""
import csv
import io
import math
from collections import defaultdict
from datetime import date

DEFAULTS = {
    'days': 90, 'retention': {'Телеметрия': 365, 'Отчёты': 730, 'Журналы': 180},
    'rub_gb': 2.0, 'kwh_gb': 0.001, 'tariff': 7.0,
    'target': 1.35, 'limit': 1.55, 'budget_gb': 0.005,
}
WEIGHTS = {'volume': 0.15, 'redundancy': 0.25, 'freshness': 0.20, 'quality': 0.40}
COLUMNS = ('date', 'it', 'cooling', 'other', 'total')
MANDATORY = ('name', 'kind', 'owner', 'department', 'category', 'created',
             'modified', 'accessed', 'size', 'sha256', 'copy_type')


def parse_csv(content):
    """Проверка структуры. Ошибочные числовые поля сохраняются для аудита."""
    try:
        table = csv.DictReader(io.StringIO(content.decode('utf-8-sig')), strict=True)
        if tuple(table.fieldnames or ()) != COLUMNS:
            raise ValueError('Ожидается заголовок date,it,cooling,other,total.')
        rows = list(table)
        if not rows or any(None in r or None in r.values() for r in rows):
            raise ValueError('Нужны строки ровно из пяти полей.')
        return rows
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError('Проверьте кодировку UTF-8 и кавычки в CSV.') from exc


def _day(value):
    try:
        day = date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except (ValueError, TypeError):
        return None


def _blank(row, fields):
    return any(row.get(k) is None or not str(row[k]).strip() for k in fields)


def _classify(row, today):
    if _blank(row, COLUMNS):
        return 'Пропуск'
    day = _day(row['date'])
    try:
        numbers = tuple(float(row[k]) for k in COLUMNS[1:])
    except (TypeError, ValueError, OverflowError):
        return 'Ошибка проверки'
    it, cooling, other, total = numbers
    if (not day or day > today or it < 0.01 or total < it or
            not all(math.isfinite(x) and 0 <= x <= 1e9 for x in numbers)):
        return 'Ошибка проверки'
    if abs(total - it - cooling - other) > 0.0100001:
        return 'Противоречие'
    return numbers


def _energy(groups, settings, issues):
    daily = []
    repeats = 0
    for day, entries in sorted(groups.items()):
        # При расхождении источников ни одной версии суток нельзя доверять.
        numbers = entries[0][1]
        if any(values != numbers for _, values in entries):
            for key, _ in entries:
                issues[key] = 'Противоречие'
            continue
        repeats += len(entries) - 1
        it, cooling, other, total = numbers
        daily.append(dict(date=day, it=it, cooling=cooling, other=other, total=total,
                          pue=total / it, cost=total * settings['tariff'],
                          alert=total / it > settings['limit']))
    sums = {k: sum(day[k] for day in daily) for k in COLUMNS[1:]}
    peak = max(daily, key=lambda x: x['total'], default=None)
    # ИТ и прочие расходы фиксированы, экономить можно только на охлаждении.
    saving = sum(min(d['cooling'], max(0, d['total'] - settings['target'] * d['it']))
                 for d in daily)
    return dict(**sums, daily=daily, days=len(daily),
                pue=sums['total'] / sums['it'] if daily else 0,
                cost=sums['total'] * settings['tariff'],
                peak=peak['total'] if peak else 0, peak_date=peak['date'] if peak else '—',
                alerts=sum(d['alert'] for d in daily), repeats=repeats,
                excluded=sum(line > 0 for _, line in issues),
                saving_kwh=saving, saving_rub=saving * settings['tariff'])


def _quality(items, today, settings, flags):
    groups, issues = defaultdict(list), {}
    n = len(items)
    for obj in items:
        oid = obj['id']
        rows = obj.get('readings') or []
        dates = [_day(obj.get(k)) for k in ('created', 'modified', 'accessed')]
        if _blank(obj, MANDATORY):
            issues[oid, 0] = 'Пропуск'
        elif (not all(dates) or max(dates) > today or dates[0] > min(dates[1:])
              or obj['category'] not in settings['retention']
              or obj['copy_type'] not in ('original', 'backup', 'derived')
              or (obj['category'] == 'Телеметрия' and not rows)):
            issues[oid, 0] = 'Ошибка проверки'
        n += len(rows)
        for pos, row in enumerate(rows, 1):
            values = _classify(row, today)
            if isinstance(values, str):
                issues[oid, pos] = values
            else:
                groups[row['date']].append(((oid, pos), values))
    energy = _energy(groups, settings, issues)
    for (oid, _), reason in issues.items():
        if reason not in flags[oid]:
            flags[oid].append(reason)
    return energy, n, issues


def _inventory(items, today, settings, flags):
    seen, versions, duplicates, ages = {}, set(), {}, []
    # Приоритет оригинала, затем наиболее свежей редакции. ID разрешает ничьи.
    ordered = sorted(items, key=lambda x: (x.get('copy_type') == 'original',
                                           x.get('modified') or '', -x['id']), reverse=True)
    for obj in ordered:
        oid, sha = obj['id'], obj.get('sha256')
        if sha and sha in seen:
            duplicates[oid] = seen[sha]
            flags[oid].append('Дубликат')
        elif sha:
            seen[sha] = oid
        if obj.get('family') and oid not in duplicates and obj.get('copy_type') == 'original':
            key = (obj.get('owner'), obj.get('category'), obj['family'])
            if key in versions:
                flags[oid].append('Старая версия')
            versions.add(key)
        created, accessed = _day(obj.get('created')), _day(obj.get('accessed'))
        if accessed and (today - accessed).days >= settings['days']:
            flags[oid].append('Нет обращений')
        if created and created <= today:
            age = (today - created).days
            ages.append(age)
            term = settings['retention'].get(obj.get('category'))
            if term is not None and age >= term:
                flags[oid].append('Срок истёк')
    return duplicates, ages


def analyze(items, settings, today, *, _forecast=True):
    """Все доли в процентах. Объёмы логические, до шифрования, в байтах."""
    items = [obj for obj in items if not obj.get('archived')]
    flags = {obj['id']: [] for obj in items}
    duplicates, ages = _inventory(items, today, settings, flags)
    energy, n, details = _quality(items, today, settings, flags)
    issues = list(details.values())
    sizes = {obj['id']: int(obj.get('size') or 0) for obj in items}
    total = sum(sizes.values())
    compressed = sum(obj.get('compressed') or 0 for obj in items)

    def distribution(key):
        result = defaultdict(int)
        for obj in items:
            result[obj.get(key) or 'Не указано'] += sizes[obj['id']]
        return dict(sorted(result.items(), key=lambda p: -p[1]))

    def footprint(ids):
        size = sum(sizes[i] for i in ids)
        return dict(size=size, rub=size / 1e9 * settings['rub_gb'],
                    kwh=size / 1e9 * settings['kwh_gb'])

    def fraction(ids):
        return 100 * footprint(ids)['size'] / total if total else 0

    def flagged(reason):
        return {oid for oid in flags if reason in flags[oid]}

    backup = {o['id'] for o in items if o.get('copy_type') == 'backup'}
    derived = {o['id'] for o in items if o.get('copy_type') == 'derived'}
    extra = set(duplicates) | flagged('Старая версия')
    redundant = extra | backup | derived
    dark, expired = flagged('Нет обращений'), flagged('Срок истёк')
    stale = dark | expired
    # Отдельная резервная копия сама по себе не основание для удаления.
    eligible = extra | stale
    candidates = [
        dict(id=o['id'], name=o.get('name') or 'Без имени', size=sizes[o['id']],
             reason=', '.join(flags[o['id']]),
             action='Проверить для удаления' if o['id'] in expired else 'Проверить для архива')
        for o in items if o['id'] in eligible
    ]
    candidates.sort(key=lambda c: -c['size'])
    risks = dict(volume=min(100, 100 * total / (settings['budget_gb'] * 1e9)),
                 redundancy=fraction(redundant), freshness=fraction(stale),
                 quality=100 * len(issues) / n if n else 0)
    index = 100 - sum(WEIGHTS[k] * risk for k, risk in risks.items()) if items else 0
    remaining = [o for o in items if o['id'] not in eligible]
    projected = index
    if _forecast and candidates:
        projected = analyze(remaining, settings, today, _forecast=False)['index']
    tips = []
    if not items:
        tips.append('Добавьте файлы для расчёта показателей.')
    if duplicates:
        tips.append('Сверьте контрольные суммы и подтвердите дубликаты перед архивированием.')
    if stale:
        tips.append('Проверьте сроки и основания для хранения. Согласуйте перенос в архив.')
    if issues:
        tips.append('Исправьте пропуски и расхождения по исходным журналам приборов учёта.')
    if energy['alerts']:
        tips.append('Проверьте охлаждение в дни превышения порога PUE.')
    if total > settings['budget_gb'] * 1e9:
        tips.append('Превышен лимит активного хранения. Проверьте копии и ранние версии.')
    if not tips:
        tips.append('Продолжайте контроль качества и проверяйте резервные копии.')
    return dict(
        count=len(items), size=total, flags=flags, duplicates=duplicates,
        errors=[dict(id=oid, row=line, reason=reason)
                for (oid, line), reason in sorted(details.items())],
        index=index, projected_index=projected, risks=risks, energy=energy,
        by_kind=distribution('kind'), by_category=distribution('category'),
        by_department=distribution('department'), compression=total / compressed if compressed else 0,
        duplicate_pct=fraction(duplicates), backup_pct=fraction(backup),
        derived_pct=fraction(derived), dark_pct=fraction(dark), expired_pct=fraction(expired),
        avg_age=sum(ages) / len(ages) if ages else 0, max_age=max(ages, default=0),
        quality_n=n, missing_pct=100 * issues.count('Пропуск') / n if n else 0,
        invalid_pct=100 * issues.count('Ошибка проверки') / n if n else 0,
        anomaly_pct=100 * issues.count('Противоречие') / n if n else 0,
        storage=footprint(sizes), redundant=footprint(redundant), stale=footprint(stale),
        waste=footprint(redundant | stale), savings=footprint(eligible),
        candidates=candidates, tips=tips,
    )
