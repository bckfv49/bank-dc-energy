"""Веб-интерфейс учебной системы мониторинга ЦОД."""
import hmac
import secrets
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO
from pathlib import Path
from threading import Event, Thread

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from analytics import analyze, WEIGHTS
from backups import MOSCOW
from domain import (ROLES, LABELS, add, initialize, log, measure, records,
                    register, update_config)
from inventory import COPY, content, expired, make_asset, scan
from reports import export
from storage import Store


def fmt(value, digits=0):
    return f'{value:,.{digits}f}'.replace(',', '\u202f').replace('.', ',')


def create_app(root=None, clock=lambda: datetime.now(MOSCOW).date()):
    app = Flask(__name__)
    store = Store(root or Path(app.instance_path))
    app.store = store
    app.config.update(SECRET_KEY=store.secret, MAX_CONTENT_LENGTH=6_000_000,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=2))
    app.jinja_env.filters['n'] = fmt
    app.jinja_env.globals.update(roles=ROLES, copies=COPY, labels=LABELS, weights=WEIGHTS)

    @app.after_request
    def headers(response):
        response.headers.update({
            'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store',
            'Referrer-Policy': 'no-referrer'})
        return response

    @app.errorhandler(Exception)
    def problem(error):
        code = 400 if isinstance(error, ValueError) else 500
        if isinstance(error, HTTPException):
            code = error.code
        if code == 500:
            app.logger.exception('Ошибка операции')
        hints = {400: 'Проверьте заполнение полей.', 403: 'Недостаточно прав или форма устарела.',
                 404: 'Страница или объект не найдены.', 405: 'Способ обращения недоступен.',
                 413: 'Файл превышает лимит 5 МБ.', 500: 'Проверьте доступность хранилища и свободное место.'}
        msg = str(error) if isinstance(error, ValueError) else hints.get(code, 'Повторите запрос.')
        return render_template('error.html', code=code, message=msg), code

    def access(*roles):
        def decorate(view):
            @wraps(view)
            def run(**kwargs):
                g.today = clock()
                g.csrf = session.setdefault('csrf', secrets.token_urlsafe(24))
                if request.method == 'POST' and not hmac.compare_digest(
                        request.form.get('csrf', '').encode(), g.csrf.encode()):
                    abort(403)
                with store.transaction() as s:
                    g.s = s
                    g.cfg = s.get('settings:config')
                    g.user = s.get('user:' + session.get('name', ''))
                    if g.user and g.user['token'] != session.get('token'):
                        g.user = None
                    if view.__name__ == 'login':
                        return view()
                    if not g.user:
                        return redirect(url_for('login'))
                    g.name, g.role = g.user['name'], g.user['role']
                    if roles and g.role not in roles:
                        abort(403)
                    g.objects = [o for o in records(s, 'asset')
                                 if g.role != 'owner' or o['owner'] == g.name]
                    if request.method == 'GET' and view.__name__ not in ('download', 'report'):
                        log(s, g.name, 'Просмотр · ' + request.path)
                    return view(**kwargs)
            return run
        return decorate

    def metrics():
        return analyze(g.objects, g.cfg, g.today)

    def commit_action(description, destination='catalog', snapshot=True):
        log(g.s, g.name, description)
        if snapshot:
            measure(g.s, g.today, description)
        flash(description)
        return redirect(url_for(destination))

    @app.route('/login', methods=['GET', 'POST'])
    @access()
    def login():
        setup = g.cfg is None
        signup = request.args.get('mode') == 'register'
        if request.method == 'GET':
            return render_template('login.html', setup=setup, signup=signup)
        form = request.form
        name, password = form['name'].strip().lower(), form['password']
        if setup:
            if form.get('mode') != 'setup':
                abort(403)
            accounts = initialize(g.s, name, password, 'demo' in form, g.today)
        elif signup:
            register(g.s, name, password)
        else:
            user = g.s.get('user:' + name)
            if not user or len(password) > 128 or not check_password_hash(user['password'], password):
                log(g.s, name[:30], 'Отказ во входе')
                return render_template('login.html', error='Проверьте логин и пароль.'), 401
        session.clear()
        session.permanent = True
        session.update(name=name, token=g.s['user:' + name]['token'])
        log(g.s, name, 'Вход')
        if setup and accounts:
            return render_template('accounts.html', accounts=accounts)
        return redirect('/')

    @app.post('/logout')
    @access()
    def logout():
        log(g.s, g.name, 'Выход')
        session.clear()
        return redirect('/login')

    @app.get('/')
    @access()
    def home():
        a = metrics()
        return render_template('home.html', a=a, e=a['energy'],
                               users=len(records(g.s, 'user')), total=len(g.objects))

    @app.get('/ecology')
    @access()
    def ecology():
        return render_template('ecology.html', a=metrics(),
                               history=g.s['history'][::-1] if g.role != 'owner' else [])

    @app.post('/check')
    @access('steward', 'admin')
    def check():
        a = metrics()
        return commit_action(f'Проверено записей — {a["quality_n"]}. '
                             f'Ошибок в показаниях — {a["energy"]["excluded"]}.', 'ecology')

    @app.get('/catalog')
    @access()
    def catalog():
        q = request.args
        a = metrics()
        rows = g.objects
        for key in ('kind', 'category'):
            if q.get(key):
                rows = [o for o in rows if o[key].casefold() == q[key].casefold()]
        if q.get('q'):
            rows = [o for o in rows if q['q'].casefold() in
                    ' '.join(o[k] for k in ('name','department','family','owner','sha256')).casefold()]
        if q.get('status') in ('active', 'archive', 'pending'):
            rows = [o for o in rows if {'active': not o['archived'], 'archive': o['archived'],
                                        'pending': o.get('pending')}[q['status']]]
        try:
            lo, hi = int(q.get('min') or 0), int(q.get('max') or 10**12)
            if lo < 0 or hi < lo:
                raise ValueError
            before = q.get('before') or '9999-12-31'
            datetime.strptime(before, '%Y-%m-%d')
        except ValueError as exc:
            raise ValueError('Проверьте дату и диапазон объёма в байтах.') from exc
        rows = [o for o in rows if lo <= o['size'] <= hi and o['accessed'] <= before]
        sort = q.get('sort', 'name')
        if sort not in ('name','size','accessed','created','modified','kind','issues','id'):
            abort(400)
        rows.sort(key=lambda o: len(a['flags'].get(o['id'], [])) if sort == 'issues'
                  else o[sort].casefold() if sort == 'name' else o[sort], reverse=bool(q.get('desc')))
        return render_template('catalog.html', rows=rows, a=a, q=q, total=len(g.objects))

    def obj_by_id(oid):
        obj = g.s.get(f'asset:{oid}')
        if obj is None or obj not in g.objects:
            abort(404)
        return obj

    @app.route('/item/<int:oid>', methods=['GET', 'POST'])
    @access()
    def item(oid):
        obj = obj_by_id(oid) if oid else None
        if not oid and g.role == 'auditor':
            abort(403)
        if request.method == 'GET':
            return render_template('item.html', o=obj, a=metrics(),
                                   due=bool(obj and expired(obj, g.cfg, g.today)))
        if g.role == 'auditor' or (obj and obj['archived']):
            abort(403)
        f = request.form
        if f['category'] not in g.cfg['retention']:
            abort(400)
        upload = request.files.get('upload')
        if upload and obj and g.role == 'steward':
            abort(403)
        if upload:
            raw = upload.read()
        elif obj:
            raw = content(obj)
        else:
            raise ValueError('Выберите файл для загрузки.')
        name = f['name'].strip() or (upload.filename if upload else obj['name'])
        fields = make_asset(raw, name, f['category'], f['department'].strip(),
                            f['family'].strip(), f['copy_type'], obj['owner'] if obj else g.name, g.today)
        if not obj:
            add(g.s, fields, g.name)
            measure(g.s, g.today, 'Новый объект')
            flash('В каталог добавлен файл ' + name)
            return redirect('/catalog')
        fields.update(created=obj['created'], accessed=obj['accessed'], confirmed=False, pending='',
                      origin='Загрузка' if upload else obj['origin'])
        changes = [k for k in ('name','category','department','family','copy_type','sha256')
                   if obj[k] != fields[k]]
        if upload:
            obj.pop('source_owner', None)
        obj.update(fields)
        return commit_action(f'Изменён объект № {oid} · ' + ', '.join(changes or ['метаданные']))

    @app.post('/scan')
    @access('admin')
    def import_files():
        try:
            batch, skipped = scan(store.inbox, g.name, g.today,
                                  {(o['name'], o['sha256']) for o in g.objects})
        except OSError as exc:
            raise ValueError('Проверьте наличие файлов и разрешения на чтение instance/inbox.') from exc
        for obj in batch:
            add(g.s, obj, g.name)
        return commit_action(f'Инвентаризация · добавлено {len(batch)}, пропущено {skipped}')

    @app.post('/download/<int:oid>')
    @access('owner','steward','admin')
    def download(oid):
        obj = obj_by_id(oid)
        raw = content(obj)
        obj['accessed'] = str(g.today)
        log(g.s, g.name, f'Получено содержимое № {oid}')
        measure(g.s, g.today, 'Обращение к файлу')
        return send_file(BytesIO(raw), mimetype='application/octet-stream',
                         as_attachment=True, download_name=obj['name'])

    @app.post('/action/<int:oid>')
    @access('owner', 'steward', 'admin')
    def action(oid):
        obj, op = obj_by_id(oid), request.form['op']
        if op == 'confirm' and g.role in ('steward','admin'):
            original = metrics()['duplicates'].get(oid)
            if not original:
                raise ValueError('У объекта нет активного оригинала с той же контрольной суммой.')
            obj['confirmed'] = True
            return commit_action(f'Подтверждён дубль № {oid} объекта № {original}')
        if op == 'reject' and g.role == 'admin':
            obj['pending'] = ''
            return commit_action(f'Заявка № {oid} отклонена')
        if op not in ('archive','delete','return') or (op == 'archive' and obj['archived']):
            abort(400)
        label = {'archive':'Архивация','delete':'Удаление','return':'Возврат из архива'}[op]
        if g.role in ('owner', 'steward') and op != 'return':
            obj['pending'] = op
            return commit_action(f'Заявка · {label} № {oid}', snapshot=False)
        if g.role != 'admin' or request.form.get('approve') != 'yes':
            abort(403)
        due = expired(obj, g.cfg, g.today)
        if op == 'delete':
            if not obj['archived'] or not due:
                raise ValueError('Удаление возможно только из архива по истечении срока.')
            del g.s[f'asset:{oid}']
        elif op == 'return':
            if not obj['archived'] or (due and g.cfg['auto']):
                raise ValueError('Продлите срок хранения перед возвратом файла.')
            obj.update(archived=False, pending='')
        else:
            obj.update(archived=True, pending='')
        return commit_action(f'{label} № {oid} · {obj["name"]} подтверждено')

    @app.route('/settings', methods=['GET','POST'])
    @access('admin','steward')
    def settings():
        if request.method == 'POST':
            update_config(g.cfg, request.form)
            return commit_action('Применены сроки хранения, пороги и тарифы', 'settings')
        return render_template('settings.html')

    @app.route('/users', methods=['GET','POST'])
    @access('admin')
    def users():
        if request.method == 'POST':
            name, role = request.form['name'], request.form['role']
            user = g.s.get('user:' + name)
            if not user or name == g.name or role not in ROLES:
                abort(403)
            previous = user['role']
            user.update(role=role, token=secrets.token_hex(16))
            return commit_action(f'{name} · {ROLES[previous]} → {ROLES[role]}', 'users', False)
        return render_template('users.html', users=records(g.s, 'user'))

    @app.route('/profile', methods=['GET','POST'])
    @access()
    def profile():
        if request.method == 'POST':
            if not check_password_hash(g.user['password'], request.form['old']):
                raise ValueError('Неверный текущий пароль.')
            new = request.form['new']
            if not 10 <= len(new) <= 128 or not new.strip():
                raise ValueError('Требуется от 10 до 128 символов.')
            g.user.update(password=generate_password_hash(new, method='scrypt'), token=secrets.token_hex(16))
            session['token'] = g.user['token']
            return commit_action('Пароль изменён', 'profile', False)
        return render_template('profile.html')

    @app.route('/backups', methods=['GET','POST'])
    @access('admin')
    def backups():
        service = store.copies
        verification = None
        if request.method == 'POST':
            op, key = request.form['op'], request.form.get('key')
            if op in ('full', 'incremental'):
                key = service.create(g.s, incremental=op == 'incremental')
                return commit_action('Создана копия · ' + key, 'backups', False)
            if op == 'verify':
                verification = service.verify(key)
                log(g.s, g.name, 'Проверена копия · ' + key)
            elif op == 'restore' and request.form.get('approve') == 'yes':
                recovered = service.restore(key)
                for obj in records(recovered, 'asset'):
                    content(obj)
                # Журнал доступа должен пережить откат пользовательских данных.
                trail = {k: v for k, v in g.s.items() if k.startswith('event:')}
                g.s.clear()
                g.s.update(recovered)
                g.s.update(trail)
                for user in records(g.s, 'user'):
                    user['token'] = secrets.token_hex(16)
                log(g.s, g.name, 'Восстановлена копия · ' + key)
                session.clear()
                flash('Данные восстановлены. Войдите с паролем на момент копирования.')
                return redirect('/login')
            else:
                abort(400)
        return render_template('backups.html', rows=service.list(), verification=verification)

    @app.get('/audit')
    @access('admin','auditor')
    def audit():
        rows = [g.s[k] for k in sorted(g.s, reverse=True) if k.startswith('event:')]
        return render_template('audit.html', rows=rows)

    @app.get('/report.csv')
    @access('admin','auditor')
    def report():
        log(g.s, g.name, 'Выгружен отчёт CSV')
        return send_file(BytesIO(export(metrics(), g.cfg, g.s['history'])), mimetype='text/csv',
                         as_attachment=True, download_name='energy-report.csv')

    @app.get('/about')
    @access()
    def about():
        return render_template('about.html')

    return app


def timer(app):
    """Проверка сроков при старте и затем каждый час."""
    wait = Event()
    while True:
        try:
            with app.store.transaction() as state:
                cfg = state.get('settings:config')
                today = datetime.now(MOSCOW).date()
                if cfg and cfg['auto'] and any(not o['archived'] and expired(o, cfg, today)
                                               for o in records(state, 'asset')):
                    measure(state, today, 'Плановая архивация')
        except Exception:
            app.logger.exception('Не удалось выполнить регламент хранения')
        wait.wait(3600)


if __name__ == '__main__':
    from waitress import serve
    application = create_app()
    Thread(target=timer, args=(application,), daemon=True).start()
    print('Откройте http://127.0.0.1:8080', flush=True)
    serve(application, host='127.0.0.1', port=8080, threads=4)
