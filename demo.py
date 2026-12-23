"""Детерминированный синтетический набор без банковских и персональных данных."""
import hashlib
import zlib
from datetime import timedelta

from analytics import parse_csv


def generate(today):
    files = []

    def day(age):
        return (today - timedelta(days=age)).isoformat()

    def add(name, category, department, age, access, content, family='', copy='original'):
        kind = name.rsplit('.', 1)[1]
        files.append(dict(
            name=name, kind=kind, owner='operator', department=department, category=category,
            created=day(age), modified=day(age), accessed=day(access), size=len(content),
            sha256=hashlib.sha256(content).hexdigest(), compressed=len(zlib.compress(content)),
            family=family, copy_type=copy, archived=False, content=content,
            readings=parse_csv(content) if kind == 'csv' else [],
        ))

    # 30 суток. Два дня каждого недельного цикла ИТ-нагрузка снижена.
    header = 'date,it,cooling,other,total\n'
    for block in range(3):
        data = header
        for i in range(block * 10, block * 10 + 10):
            it = 12000 + (i * 371 % 1300) - (1200 if i % 7 >= 5 else 0)
            cooling = 3500 + (i * 317 % 1400) + (2700 if i in (6, 14, 21, 22, 27) else 0)
            other = 1100 + i * 31 % 240
            data += f'{day(30 - i)},{it},{cooling},{other},{it + cooling + other}\n'
        add(f'energy_{block + 1}.csv', 'Телеметрия', 'Энергослужба', 21 - block * 10,
            1, data.encode())
        if block == 0:
            add('energy_1_copy.csv', 'Телеметрия', 'Энергослужба', 19, 3,
                data.encode(), copy='backup')

    # Контрольный импорт: пропуск, отрицательное значение, дисбаланс, спорная пара.
    errors = (f'{day(31)},12500,,1200,17800\n'
              f'{day(32)},12500,-500,1200,13200\n'
              f'{day(33)},12500,3800,1200,18200\n'
              f'{day(34)},12500,3800,1200,17500\n'
              f'{day(34)},12400,3800,1200,17400\n')
    add('recheck.csv', 'Телеметрия', 'Энергослужба', 30, 2, (header + errors).encode())

    # Старые журналы содержат по одному отсчёту в минуту для четырёх рядов.
    for age, access in [(149, 124), (117, 101), (86, 27), (42, 3), (3, 1)]:
        content = ''.join(
            f'{day(age)} {i // 60:02}:{i % 60:02} row={rack} '
            f'kw={110 + (i * rack + age) % 25} inlet_C={19 + (i + rack) % 6}\n'
            for i in range(1440) for rack in range(1, 5)
        ).encode()
        add(f'racks_{age:03}.log', 'Журналы', 'Эксплуатация', age, access, content)
        if age == 149:
            add('racks_copy.log', 'Журналы', 'Эксплуатация', 142, 113, content, copy='backup')
        if age == 42:
            add('racks_extract.log', 'Журналы', 'Аналитика', 40, 4,
                b'\n'.join(content.splitlines()[::4]) + b'\n', copy='derived')

    for revision, age in enumerate((140, 45, 5), 1):
        content = ''.join(f'CH-{i:04} | cycle={revision} | T={18 + i % 7} C | OK\n'
                          for i in range(3600)).encode()
        add(f'chillers_v{revision}.txt', 'Отчёты', 'Эксплуатация', age, age - 3,
            content, family='chillers')
    return files
