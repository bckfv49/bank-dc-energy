import re
import sys
import tempfile
from pathlib import Path

here = Path(__file__).resolve().parent
base = (
    Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else here.parent / "build/Energy"
)
sys.path.insert(0, str(base))
import launch


def test(temp):
    app, ticket, logins = launch.setup(temp, True)
    c = app.test_client()
    r = c.get(ticket, follow_redirects=True)
    assert r.status_code == 200 and "546585" in re.sub(r"\s", "", r.text)
    assert c.get(ticket).status_code == 404
    for page in [
        "/",
        "/catalog",
        "/ecology",
        "/item/5",
        "/settings",
        "/backups",
        "/users",
        "/audit",
        "/about",
        "/report.csv",
        "/static/energy.svg",
    ]:
        res = c.get(page)
        assert res.status_code == 200, (page, res.status_code)
    with c.session_transaction() as state:
        csrf = state["csrf"]
    assert c.post("/logout", data={"csrf": csrf}).status_code == 302
    for user, password in logins.items():
        c = app.test_client()
        c.get("/login")
        with c.session_transaction() as state:
            csrf = state["csrf"]
        assert (
            c.post(
                "/login", data=dict(name=user, password=password, csrf=csrf)
            ).status_code
            == 302
        )
        assert c.get("/").status_code == 200
    app.store.engine.dispose()
    app, ticket, logins = launch.setup(temp / "plain", False)
    assert "Первый запуск" in app.test_client().get("/login").text
    app.store.engine.dispose()


with tempfile.TemporaryDirectory(prefix="Проверка запуска ") as tmp:
    test(Path(tmp))
print("PASS: auto-entry, all pages, role logins, new persistent store.")
