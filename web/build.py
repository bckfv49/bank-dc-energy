"""Собрать автономную страницу из шаблона, стилей и набора примеров приложения."""

import datetime
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader

p = Path(__file__).parent.resolve()
orig = p.parent
sys.path.insert(0, str(orig))
from analytics import DEFAULTS, analyze
from demo import generate

today = datetime.date(2026, 12, 23)
items = generate(today)
for i, o in enumerate(items, 1):
    o["id"] = i
    content = o.pop("content").decode()
    o["preview"] = (
        content if o["kind"] == "csv" else "\n".join(content.splitlines()[:10])
    )
a = analyze(items, DEFAULTS, today)
assert a["energy"]["total"] == 546585 and round(a["index"], 2) == 74.95
nav = (
    Environment(loader=FileSystemLoader(orig / "templates"))
    .get_template("base.html")
    .render(
        get_flashed_messages=lambda: [],
        g=dict(role="admin", name="demo"),
        request=dict(path="/"),
        roles=dict(admin="Демо"),
    )
)
nav = nav[nav.index("<aside>") : nav.index('<div class="who">')]
nav = re.sub('<a href="/users".*?</a>', "", nav, flags=re.S)
nav = (
    nav.replace("Об авторе", "О проекте")
    .replace('href="/"', 'href="#home"')
    .replace('href="/', 'href="#')
    .replace('aria-current="page"', "")
)
nav += """<div class="who"><div><b>Демо</b><small>В этой вкладке</small></div><button class="plain" data-act="reset">Сбросить</button></div></nav></aside>"""
icon = "data:image/svg+xml," + quote(
    (orig / "static/energy.svg").read_text(encoding="utf-8"), safe=""
)
nav = nav.replace("/static/energy.svg", icon)
css = (orig / "static/style.css").read_text(encoding="utf-8") + (
    p / "demo.css"
).read_text(encoding="utf-8")
from inventory import make_asset

raw = (orig / "examples/energy.csv").read_bytes()
extra = make_asset(
    raw, "energy.csv", "Телеметрия", "Энергослужба", "", "original", "demo", today
)
extra.update(id=16, preview=raw.decode())
extra.pop("blob")
seed = json.dumps(
    dict(base=items, cfg=DEFAULTS, exampleFile=extra),
    ensure_ascii=False,
    separators=(",", ":"),
).replace("<", "\\u003c")
js = (p / "demo.js").read_text(encoding="utf-8")
assert "</script" not in js.lower()
html = f'''<!doctype html><html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<title>Энергоучёт · ЦОД банка</title><link rel="icon" type="image/svg+xml" href="{icon}">
<style>{css}</style></head>
<body>{nav}
<main class="workspace" id="app"><noscript>Для расчётов откройте файл в браузере с включённым JavaScript.</noscript></main>
<div role="status" id="toast" hidden></div>
<script>const START={seed};\n{js}</script></body></html>'''
(p / "Energy-Demo.html").write_bytes(html.encode("utf-8"))
print("Готово", p / "Energy-Demo.html")
