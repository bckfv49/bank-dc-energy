"""Операции с каталогом и журналом внутри транзакции."""
import base64
import math
import re
import secrets
import zlib
from copy import deepcopy
from datetime import datetime

from werkzeug.security import generate_password_hash

from analytics import analyze, DEFAULTS
from backups import MOSCOW
from demo import generate
from inventory import apply_retention

ROLES = {'admin': 'Администратор', 'steward': 'Дата-стюард',
         'owner': 'Владелец', 'auditor': 'Аудитор'}
LABELS = {'volume': 'Объём', 'redundancy': 'Избыточность',
          'freshness': 'Неактуальность', 'quality': 'Ошибки качества'}


def records(state, prefix):
    return [v for k, v in state.items() if k.startswith(prefix + ':')]


def log(state, actor, action):
    now = datetime.now(MOSCOW)
    key = 'event:' + now.isoformat() + secrets.token_hex(4)
    state[key] = dict(time=now.strftime('%Y-%m-%d %H:%M:%S'), actor=actor, action=action)


def register(state, name, password, role='owner'):
    if not re.fullmatch('[a-z0-9_]{3,30}', name):
        raise ValueError('Логин — 3–30 латинских букв, цифр или знаков подчёркивания.')
    if 'user:' + name in state:
        raise ValueError('Этот логин занят.')
    if not 10 <= len(password) <= 128 or not password.strip():
        raise ValueError('Длина пароля — от 10 до 128 символов.')
    state['user:' + name] = dict(name=name, role=role, token=secrets.token_hex(16),
                                 password=generate_password_hash(password, method='scrypt'))
    log(state, name, 'Создан профиль · ' + ROLES[role])


def add(state, obj, actor):
    config = state['settings:config']
    config['counter'] += 1
    key = config['counter']
    state[f'asset:{key}'] = dict(obj, id=key, pending='', confirmed=False)
    log(state, actor, f'Добавлен объект № {key} · {obj["name"]}')


def measure(state, today, reason):
    config = state['settings:config']
    assets = records(state, 'asset')
    for key in apply_retention(assets, config, today):
        log(state, 'Регламент', f'Архивирован объект № {key} по сроку хранения')
    a = analyze(assets, config, today)
    state['history'].append(dict(at=datetime.now(MOSCOW).strftime('%d.%m %H:%M'),
                                 reason=reason, size=a['size'], count=a['count'],
                                 index=a['index'], **a['risks']))


def initialize(state, name, password, demo, today):
    if demo and name in ('operator', 'steward', 'auditor'):
        raise ValueError('Для администратора выберите другой логин.')
    register(state, name, password, 'admin')
    state['settings:config'] = dict(deepcopy(DEFAULTS), counter=0, auto=True, demo=demo)
    accounts = {}
    if demo:
        for login, role in [('operator', 'owner'), ('steward', 'steward'), ('auditor', 'auditor')]:
            accounts[login] = secrets.token_urlsafe(12)
            register(state, login, accounts[login], role)
        for obj in generate(today):
            obj['blob'] = base64.b64encode(zlib.compress(obj.pop('content'))).decode()
            obj['origin'] = 'Учебный набор'
            add(state, obj, name)
            if state['settings:config']['counter'] in (5, 12):
                measure(state, today, 'Пакет импорта')
    measure(state, today, 'Начальное состояние')
    return accounts


def update_config(cfg, form):
    def number(field, low, high, cast=float):
        try:
            n = cast(form.get(field, '').replace(',', '.'))
            if not math.isfinite(n) or not low <= n <= high:
                raise ValueError
            return n
        except (ValueError, OverflowError) as exc:
            raise ValueError(f'Некорректное значение {field}. Диапазон от {low} до {high}.') from exc

    for key in ('tariff', 'rub_gb', 'kwh_gb', 'budget_gb'):
        cfg[key] = number(key, 1e-9, 1e9)
    cfg['target'] = number('target', 1, 10)
    cfg['limit'] = number('limit', cfg['target'], 10)
    cfg['days'] = number('days', 1, 36500, int)
    for category in cfg['retention']:
        cfg['retention'][category] = number(category, 1, 36500, int)
    cfg['auto'] = 'auto' in form
