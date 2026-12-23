"""Инвентаризация, защита от повторного импорта и сроки хранения."""
import base64
import hashlib
import os
import stat
import zlib
from datetime import date, datetime
from pathlib import Path

from analytics import parse_csv
from backups import MOSCOW

MAX_FILE = 5_000_000
COPY = {'original': 'Оригинал', 'backup': 'Резервная', 'derived': 'Производная'}


def make_asset(data, name, category, department, family, copy, owner, today):
    if not data or len(data) > MAX_FILE:
        raise ValueError('Размер файла должен быть от 1 байта до 5 МБ.')
    if not name.isprintable() or not name.strip() or '/' in name or '\\' in name or len(name) > 160:
        raise ValueError('Укажите имя файла без пути, не более 160 символов.')
    if copy not in COPY or not department.strip() or max(len(department), len(family)) > 80:
        raise ValueError('Проверьте вид копии, отдел и серию (до 80 символов).')
    rows = parse_csv(data) if category == 'Телеметрия' else []
    if len(rows) > 10000:
        raise ValueError('Одна выгрузка может содержать до 10 000 суток.')
    compressed = zlib.compress(data)
    return dict(name=name, kind=Path(name).suffix.lower()[1:] or 'bin',
                category=category, department=department, family=family,
                copy_type=copy, owner=owner, created=str(today), modified=str(today),
                accessed=str(today), size=len(data), compressed=len(compressed),
                sha256=hashlib.sha256(data).hexdigest(), readings=rows, archived=False,
                blob=base64.b64encode(compressed).decode(), origin='Загрузка')


def content(obj):
    raw = zlib.decompress(base64.b64decode(obj['blob']))
    if hashlib.sha256(raw).hexdigest() != obj['sha256']:
        raise ValueError('Контрольная сумма объекта не совпадает.')
    return raw


def file_owner(path, info):
    """Владелец файла на диске может отличаться от пользователя каталога."""
    if os.name == 'nt':
        try:
            import win32security as security
            from pywintypes import error
        except ImportError:
            return 'Не определён'
        try:
            descriptor = security.GetFileSecurity(str(path), security.OWNER_SECURITY_INFORMATION)
            sid = descriptor.GetSecurityDescriptorOwner()
            name, domain, _ = security.LookupAccountSid(None, sid)
            return f'{domain}\\{name}' if domain else name
        except (error, OSError):
            return 'Не определён'
    try:
        return path.owner()
    except (KeyError, NotImplementedError, OSError):
        return f'UID {info.st_uid}'


def scan(directory, owner, today, known):
    """Только специально выделенный входной каталог. Исходники не изменяются."""
    def stamp(seconds):
        return str(datetime.fromtimestamp(seconds, MOSCOW).date())

    result = []
    skipped = 0
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError('Нет каталога instance/inbox. Создайте его и повторите.')
    for path in sorted(directory.iterdir()):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.name.startswith('.'):
            continue
        if info.st_size > MAX_FILE:
            raise ValueError(f'{path.name}: размер файла превышает 5 МБ.')
        with path.open('rb') as f:
            if not os.path.samestat(info, os.fstat(f.fileno())):
                raise ValueError('Во время чтения файл сменился. Повторите сканирование.')
            data = f.read(MAX_FILE + 1)
        category = {'.csv': 'Телеметрия', '.log': 'Журналы'}.get(path.suffix.lower(), 'Отчёты')
        try:
            obj = make_asset(data, path.name, category, 'Эксплуатация', '',
                             'original', owner, today)
        except ValueError as exc:
            raise ValueError(f'{path.name}: {exc}') from exc
        if (path.name, obj['sha256']) in known:
            skipped += 1
            continue
        if len(result) >= 50:
            raise ValueError('За один раз допускается до 50 новых файлов.')
        created = getattr(info, 'st_birthtime', None)
        source_owner = file_owner(path, info)
        obj.update(origin='inbox', source_owner=source_owner,
                   created=stamp(created if created is not None else info.st_mtime),
                   estimated=created is None, modified=stamp(info.st_mtime),
                   accessed=stamp(info.st_atime), family=path.name)
        result.append(obj)
    return result, skipped


def expired(obj, config, today):
    age = (today - date.fromisoformat(obj['created'])).days
    return age >= config['retention'][obj['category']]


def apply_retention(objects, config, today):
    moved = []
    if config.get('auto'):
        for obj in objects:
            if not obj['archived'] and expired(obj, config, today):
                obj.update(archived=True, pending='')
                moved.append(obj['id'])
    return moved
