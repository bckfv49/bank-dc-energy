"""Запуск учебной копии на 127.0.0.1. Исходные модули лежат в project."""

import os
import secrets
import sys
import tempfile
import webbrowser
from datetime import date
from pathlib import Path
from threading import Thread, Timer

ROOT = Path(__file__).resolve().parent
sys.path.insert(
    0, str(ROOT / "project" if (ROOT / "project").is_dir() else ROOT.parent)
)
from app import create_app, timer
from domain import initialize, log
from flask import abort, redirect, session
from waitress import create_server


def open_page(url):
    try:
        if os.name == "nt":
            os.startfile(url)
        else:
            webbrowser.open(url)
    except OSError:
        print("Откройте указанный адрес вручную.", flush=True)


def setup(directory, demo):
    if not demo:
        app = create_app(directory)
        return app, "", None
    today = date(2026, 12, 23)
    app = create_app(directory, clock=lambda: today)
    password = secrets.token_urlsafe(10)
    with app.store.transaction() as s:
        accounts = initialize(s, "admin", password, True, today)
    ticket = secrets.token_urlsafe(24)
    entry = "/open/" + ticket

    @app.get(entry)
    def enter_once():
        nonlocal ticket
        with app.store.transaction() as s:
            if not ticket:
                abort(404)
            ticket = None
            session.clear()
            session.permanent = True
            session.update(name="admin", token=s["user:admin"]["token"])
            log(s, "admin", "Вход · учебный запуск")
        return redirect("/")

    return app, entry, dict(admin=password, **accounts)


def start(root, demo):
    app, entry, accounts = setup(root, demo)
    if not demo:
        Thread(target=timer, args=(app,), daemon=True).start()
    try:
        server = create_server(app, host="127.0.0.1", port=8080, threads=4)
    except OSError:
        server = create_server(app, host="127.0.0.1", port=0, threads=4)
    url = "http://127.0.0.1:" + str(server.effective_port)
    print("\nЭнергоучёт | ЦОД банка\n" + url, flush=True)
    if demo:
        print(
            "Учебный период 23.11–22.12.2026. При каждом запуске создаётся новый набор."
        )
        print(
            "После восстановления копии войдите заново. Логины и пароли на этот запуск:"
        )
        for name, value in accounts.items():
            print(f"  {name:10}  {value}")
    else:
        print("Данные сохраняются в папке data рядом с программой.")
    print(
        "Оставьте это окно открытым. Чтобы остановить сервер, нажмите Ctrl+C.",
        flush=True,
    )
    t = Timer(0.6, open_page, args=(url + entry,))
    t.daemon = True
    t.start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        app.store.engine.dispose()


if __name__ == "__main__":
    if "--normal" in sys.argv:
        start(ROOT / "data", False)
    else:
        with tempfile.TemporaryDirectory(
            prefix="energy-demo-", ignore_cleanup_errors=True
        ) as directory:
            start(Path(directory), True)
