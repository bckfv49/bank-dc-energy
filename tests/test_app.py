"""Сквозные проверки интерфейса и реальных хранилищ во временном каталоге."""
import csv
import hashlib
from datetime import date
from io import BytesIO, StringIO

import pytest
from werkzeug.security import check_password_hash

from app import create_app
from domain import records

USER = dict(name='admin', password='Temporary-test-23')
FILE = dict(name='racks.txt', department='ИТ', family='racks',
            category='Отчёты', copy_type='original')
DAY = b'date,it,cooling,other,total\n2026-12-22,100,35,10,145\n'


@pytest.fixture
def app(tmp_path):
    instance = create_app(tmp_path, clock=lambda: date(2026, 12, 23))
    instance.config['TESTING'] = True
    yield instance
    instance.store.engine.dispose()


def get(client, path, status=200):
    response = client.get(path)
    assert response.status_code == status, path
    return response.get_data(as_text=True)


def post(client, path, status=302, **values):
    with client.session_transaction() as state:
        csrf = state.get('csrf')
    if not csrf:
        get(client, '/login')
        with client.session_transaction() as state:
            csrf = state['csrf']
    response = client.post(path, data=dict(csrf=csrf, **values))
    assert response.status_code == status, path
    return response


def setup(app, demo=False):
    client = app.test_client()
    if demo:
        post(client, '/login', 200, mode='setup', demo='on', **USER)
    else:
        post(client, '/login', mode='setup', **USER)
    get(client, '/')
    return client


def upload(client, raw=b'notes', status=302, **updates):
    fields = dict(FILE, **updates)
    post(client, '/item/0', status, upload=(BytesIO(raw), 'data.txt'), **fields)


def test_entry_registration_and_sessions(app):
    c = app.test_client()
    for path in ('/', '/about', '/catalog', '/audit', '/report.csv', '/users', '/backups'):
        assert c.get(path).location == '/login'
    assert 'csrf' in get(c, '/login')
    assert c.post('/login', data=USER).status_code == 403
    post(c, '/login', 400, mode='setup', name='admin', password='x')
    c = setup(app)
    assert c.post('/users', data=dict(csrf='invalid')).status_code == 403
    post(c, '/users', 403, name='admin', role='owner')
    post(c, '/profile', 400, old='incorrect', new=USER['password'])
    other = app.test_client()
    post(other, '/login', **USER)
    post(c, '/profile', old=USER['password'], new='New-test-password')
    assert other.get('/').location == '/login'
    post(c, '/logout')
    post(c, '/login', 401, **USER)
    post(c, '/login', name='admin', password='New-test-password')
    with app.store.transaction() as s:
        hashed = s['user:admin']['password']
        assert hashed != 'New-test-password' and check_password_hash(hashed, 'New-test-password')
        assert any(e['action'] == 'Отказ во входе' for e in records(s, 'event'))


def test_demo_pages_and_report(app):
    c = setup(app, demo=True)
    for path in ('/about', '/catalog', '/item/0', '/item/1', '/ecology', '/audit',
                 '/users', '/settings', '/backups', '/profile'):
        get(c, path)
    get(c, '/item/999', 404)
    get(c, '/absent', 404)
    get(c, '/action/1', 405)
    post(c, '/check')
    r = c.get('/report.csv')
    assert r.status_code == 200 and r.mimetype == 'text/csv'
    assert 'attachment' in r.headers['Content-Disposition']
    rows = list(csv.reader(StringIO(r.data.decode('utf-8-sig')), delimiter=';'))
    values = {row[0]:row[1] for row in rows if len(row) == 2}
    assert values['Автор проекта'] == 'Сакалов Ислам Могомедович'
    assert values['Группа'] == 'ИД24-1у'
    about = get(c, '/about')
    assert all(values[key] in about for key in ('Автор проекта', 'Группа'))
    assert [values[k] for k in ('Активных файлов', 'Байт', 'total', 'it', 'cost')] == [
        '15', '1823221', '546585', '371385', '3826095']
    assert [values[k] for k in ('alerts', 'repeats', 'excluded')] == ['5', '10', '5']
    assert float(values['Индекс'].replace(',', '.')) == pytest.approx(74.94963, abs=1e-5)
    assert float(values['pue'].replace(',', '.')) == pytest.approx(546585 / 371385)
    assert sum(row[0].startswith('2026-') for row in rows) == 30
    assert next(row for row in rows if row[0] == 'savings')[1] == '939238'
    with app.store.transaction() as s:
        assert len(records(s, 'user')) == 4
        assert s['history'][-1]['count'] == 15
        assert any('Выгружен отчёт CSV' in e['action'] for e in records(s, 'event'))


def test_role_boundaries_and_requests(app):
    admin = setup(app)
    upload(admin, name='private.txt')
    c = app.test_client()
    account = dict(name='staff', password='Owner-password')
    post(c, '/login?mode=register', **account)
    assert 'private.txt' not in get(c, '/catalog')
    get(c, '/item/1', 404)
    post(c, '/download/1', 404)
    for path in ('/users', '/settings', '/audit', '/report.csv', '/backups'):
        get(c, path, 403)
    for path in ('/scan', '/check', '/users', '/backups'):
        post(c, path, 403)
    upload(c, name='own.txt')
    post(c, '/action/2', op='archive', approve='yes')
    with app.store.transaction() as s:
        assert s['asset:2']['pending'] == 'archive' and not s['asset:2']['archived']
    post(admin, '/action/2', op='reject')
    post(admin, '/users', name='staff', role='steward')
    assert c.get('/').location == '/login'
    post(c, '/login', **account)
    post(c, '/action/2', op='confirm')
    post(c, '/item/2', 403, upload=(BytesIO(b'x'), 'x.txt'), **FILE)
    post(c, '/check')
    get(c, '/users', 403)
    post(admin, '/users', name='staff', role='auditor')
    post(c, '/login', **account)
    get(c, '/audit')
    get(c, '/report.csv')
    get(c, '/item/0', 403)
    for path in ('/action/1', '/item/1', '/download/1', '/settings', '/backups', '/users'):
        post(c, path, 403)
    with app.store.transaction() as s:
        assert s['asset:2']['confirmed'] and not s['asset:2']['pending']


def test_edit_search_and_validation(app):
    c = setup(app)
    upload(c, b'broken', 400, category='Телеметрия')
    upload(c, b'', 400)
    upload(c, b'x', 400, name='../outside.log')
    upload(c, b'x', 400, department=' ')
    upload(c, b'x' * 5_000_001, 400)
    upload(c, DAY, category='Телеметрия', name='energy.csv')
    upload(c, b'hello', name='audit.txt')
    post(c, '/item/2', **dict(FILE, name='renamed.txt', department='<b>test</b>'))
    assert post(c, '/download/2', 200).data == b'hello'
    page = get(c, '/item/2')
    assert '&lt;b&gt;test&lt;/b&gt;' in page and '<b>test</b>' not in page
    page = get(c, '/catalog?q=NAME&kind=TXT&min=5&max=5&before=2026-12-23')
    assert 'renamed.txt' in page and 'energy.csv' not in page
    assert 'renamed.txt' not in get(c, '/catalog?before=2026-12-22')
    page = get(c, '/catalog?sort=size&desc=1')
    assert page.index('energy.csv') < page.index('renamed.txt')
    for query in ('sort=wrong', 'min=-1', 'max=2&min=4', 'before=2026-02-31'):
        get(c, '/catalog?' + query, 400)
    post(c, '/action/2', 403, op='archive')
    post(c, '/action/2', op='archive', approve='yes')
    post(c, '/action/2', 400, op='delete', approve='yes')
    post(c, '/action/2', op='return', approve='yes')
    with app.store.transaction() as s:
        assert s['asset:2']['name'] == 'renamed.txt' and not s['asset:2']['archived']
        assert any('Изменён объект № 2' in e['action'] for e in records(s, 'event'))


def test_source_inventory_and_repeat_scan(app):
    c = setup(app)
    inbox = app.store.inbox
    (inbox / 'energy.csv').write_bytes(DAY)
    (inbox / 'server.log').write_bytes(b'rack-2')
    (inbox / '.ignored').write_bytes(b'internal')
    (inbox / 'wrong.csv').write_bytes(b'invalid')
    post(c, '/scan', 400)
    with app.store.transaction() as s:
        assert not records(s, 'asset')
    (inbox / 'wrong.csv').unlink()
    post(c, '/scan')
    post(c, '/scan')
    with app.store.transaction() as s:
        assert len(records(s, 'asset')) == 2
        obj = s['asset:1']
        assert obj['origin'] == 'inbox' and obj['source_owner']
        assert obj['size'] == len(DAY) and obj['sha256'] == hashlib.sha256(DAY).hexdigest()
        assert obj['created'] and obj['modified'] and obj['accessed']
    assert (inbox / 'energy.csv').read_bytes() == DAY
    inbox.rename(inbox.with_name('offline'))
    post(c, '/scan', 400)


def test_retention_and_confirmed_removal(app):
    c = setup(app, demo=True)
    form = {'auto':'on', 'Телеметрия':365, 'Журналы':149, 'Отчёты':730,
            'tariff':'8,5', 'target':1.4, 'limit':1.55, 'days':90,
            'budget_gb':0.005, 'rub_gb':2, 'kwh_gb':0.001}
    post(c, '/settings', 400, **dict(form, limit=1.3))
    with app.store.transaction() as s:
        assert s['settings:config']['tariff'] == 7
    post(c, '/settings', **form)
    with app.store.transaction() as s:
        assert s['settings:config']['tariff'] == 8.5
        assert [o['id'] for o in records(s, 'asset') if o['archived']] == [6]
        assert s['history'][-1]['count'] == 14
    post(c, '/action/6', 400, op='return', approve='yes')
    post(c, '/action/6', 403, op='delete')
    post(c, '/action/6', op='delete', approve='yes')
    get(c, '/item/6', 404)
    with app.store.transaction() as s:
        assert 'asset:6' not in s
        events = records(s, 'event')
        assert any(e['actor'] == 'Регламент' and '№ 6' in e['action'] for e in events)
        assert any(e['actor'] == 'admin' and 'Удаление № 6' in e['action'] for e in events)


def test_web_recovery_integrity_and_audit(app):
    c = setup(app)
    upload(c)
    post(c, '/backups', 400, op='incremental')
    post(c, '/backups', op='full')
    post(c, '/item/1', **dict(FILE, name='restore.txt'))
    post(c, '/backups', op='incremental')
    current, base = app.store.copies.list()
    key = current['id']
    assert current['parent'] == base['id']
    post(c, '/backups', 200, op='verify', key=key)
    upload(c, b'another', name='newer.txt')
    post(c, '/backups', 400, op='restore', key=key)
    post(c, '/backups', op='restore', key=key, approve='yes')
    assert c.get('/').location == '/login'
    post(c, '/login', **USER)
    with app.store.transaction() as s:
        assert s['asset:1']['name'] == 'restore.txt' and 'asset:2' not in s
        assert s['history'][-1]['count'] == 1
        events = records(s, 'event')
        assert any('newer.txt' in e['action'] for e in events)
        assert any('Восстановлена копия' in e['action'] for e in events)
    path = app.store.copies.directory / (base['id'] + '.bak')
    path.write_bytes(path.read_bytes()[:-1])
    post(c, '/backups', 400, op='verify', key=key)
    post(c, '/backups', 400, op='restore', key=key, approve='yes')
    get(c, '/backups')
    assert post(c, '/download/1', 200).data == b'notes'


def test_persistence_encryption_and_safe_csv(app, tmp_path):
    c = setup(app)
    upload(c, name='control-document.txt')
    upload(c, name='=1+1.txt', copy_type='backup')
    report = c.get('/report.csv').data.decode('utf-8-sig')
    assert "'=1+1.txt;" in report
    assert b'control-document.txt' not in (tmp_path / 'catalog.sqlite').read_bytes()
    series, = tmp_path.glob('*.tiny')
    assert b'redundancy' not in series.read_bytes()
    reopened = create_app(tmp_path, clock=lambda: date(2026, 12, 23))
    try:
        again = reopened.test_client()
        post(again, '/login', **USER)
        assert post(again, '/download/1', 200).data == b'notes'
        with reopened.store.transaction() as s:
            assert s['history'][-1]['count'] == 2
            assert s['asset:1']['name'] == 'control-document.txt'
    finally:
        reopened.store.engine.dispose()


def test_measured_archive_scenario_and_rollback(app):
    """Проверить прогноз на действиях администратора, затем вернуть утерянную декаду."""
    from analytics import analyze

    def snapshot():
        with app.store.transaction() as s:
            a = analyze(records(s, 'asset'), s['settings:config'], date(2026, 12, 23))
            return a['count'], a['size'], a['energy']['total'], round(a['index'], 5)

    c = setup(app, demo=True)
    assert snapshot() == (15, 1_823_221, 546_585, 74.94963)
    post(c, '/backups', op='full')
    for oid in (2, 6, 7, 8, 13, 14):
        post(c, f'/action/{oid}', op='archive', approve='yes')
    expected = (9, 883_983, 546_585, 91.13288)
    assert snapshot() == expected
    post(c, '/backups', op='incremental')
    point = app.store.copies.list()[0]['id']
    assert app.store.copies.verify(point)['depth'] == 2
    post(c, '/action/4', op='archive', approve='yes')
    assert snapshot() == (8, 883_625, 359_370, 89.61813)
    post(c, '/backups', op='restore', key=point, approve='yes')
    assert snapshot() == expected


def test_batch_only_counts_new_files(app):
    c = setup(app)
    inbox = app.store.inbox
    (inbox / 'z.txt').write_bytes(b'old')
    post(c, '/scan')
    for n in range(50):
        (inbox / f'{n:02}.txt').write_bytes(str(n).encode())
    post(c, '/scan')
    with app.store.transaction() as s:
        assert len(records(s, 'asset')) == 51
    for n in range(51):
        (inbox / f'new{n:02}.txt').write_bytes(str(n).encode())
    post(c, '/scan', 400)
    with app.store.transaction() as s:
        assert len(records(s, 'asset')) == 51


def test_replacement_does_not_inherit_source_owner(app):
    c = setup(app)
    (app.store.inbox / 'racks.txt').write_bytes(b'old')
    post(c, '/scan')
    post(c, '/item/1', **FILE)
    with app.store.transaction() as s:
        assert s['asset:1']['source_owner']
    post(c, '/item/1', upload=(BytesIO(b'new'), 'racks.txt'), **FILE)
    with app.store.transaction() as s:
        obj = s['asset:1']
        assert obj['owner'] == 'admin' and obj['origin'] == 'Загрузка'
        assert not obj.get('source_owner')


def test_windows_owner_or_access_denied(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    import inventory

    path = tmp_path / 'racks.txt'
    security = SimpleNamespace(OWNER_SECURITY_INFORMATION=1,
                               GetFileSecurity=lambda path, mask: SimpleNamespace(
                                   GetSecurityDescriptorOwner=lambda: 'sid'),
                               LookupAccountSid=lambda server, sid: ('worker', 'BANK', 1))
    monkeypatch.setattr(inventory, 'os', SimpleNamespace(name='nt'))
    monkeypatch.setitem(sys.modules, 'win32security', security)
    monkeypatch.setitem(sys.modules, 'pywintypes', SimpleNamespace(error=OSError))
    info = SimpleNamespace(st_uid=0)
    assert inventory.file_owner(path, info) == r'BANK\worker'

    def denied(path, mask):
        raise PermissionError

    security.GetFileSecurity = denied
    assert inventory.file_owner(path, info) == 'Не определён'
