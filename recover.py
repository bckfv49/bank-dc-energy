"""Аварийное восстановление в новый каталог без перезаписи исходной базы."""
import argparse
import secrets
from pathlib import Path

from backups import Backups
from domain import log, records
from inventory import content
from storage import Store


def recover(source, point, target):
    key = (source / 'local.key').read_bytes()
    if len(key) != 96:
        raise ValueError('Неверная длина файла ключей.')
    state = Backups(source / 'backups', key[32:64]).restore(point)
    for obj in records(state, 'asset'):
        content(obj)
    for user in records(state, 'user'):
        user['token'] = secrets.token_hex(16)
    if not any(u['role'] == 'admin' for u in records(state, 'user')):
        raise ValueError('В копии нет администратора.')
    # Каталог должен быть новым. При восстановлении создаётся новый комплект ключей.
    target.mkdir(mode=0o700, exist_ok=False)
    store = Store(target)
    try:
        log(state, 'Локальное восстановление', 'Восстановлена копия · ' + point)
        with store.transaction() as s:
            s.update(state)
        with store.transaction() as check:
            if check != state:
                raise ValueError('Записанное состояние расходится с копией.')
    finally:
        store.engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point', help='Идентификатор точки без расширения .bak')
    parser.add_argument('target', type=Path, help='Новый каталог')
    parser.add_argument('--source', type=Path, default=Path(__file__).parent / 'instance')
    args = parser.parse_args()
    try:
        recover(args.source, args.point, args.target)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print('Проверено и восстановлено в', args.target)
