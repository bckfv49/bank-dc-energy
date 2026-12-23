"""Сопоставить результаты браузерной версии с расчётами analytics.py. Нужен Node.js."""

import copy
import datetime
import json
import math
import pathlib
import random
import subprocess
import sys
import tempfile

p = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(p.parent))
from analytics import analyze

src = (p / "Energy-Demo.html").read_text(encoding="utf-8")
assert (
    "csrf" not in src
    and "token=" not in src
    and "secret_key" not in src
    and "local.key" not in src
)
js = src.split("<script>")[1].split("</script>")[0]
seed = json.loads(js.split("const START=")[1].split(";\n")[0])
scenarios = []
random.seed(90)
for i in range(110):
    state = copy.deepcopy(dict(files=seed["base"], cfg=seed["cfg"]))
    if i == 1:
        for f in state["files"]:
            f["archived"] = f["id"] in [2, 6, 7, 8, 13, 14]
    elif i == 2:
        state["files"][3]["archived"] = True
    elif i == 3:
        state["files"].append(seed["exampleFile"])
    elif i == 4:
        state["files"] = []
    elif i > 4:
        for f in state["files"]:
            f["archived"] = random.random() < 0.25
        state["cfg"].update(
            days=random.randint(20, 170),
            tariff=round(random.uniform(2, 12), 2),
            limit=1.6,
            target=1.3,
            budget_gb=0.0025,
        )
    scenarios.append(state)
js += '\nconst input=JSON.parse(require("fs").readFileSync(0,"utf8"));console.log(JSON.stringify(input.map(s=>{const a=analyze(s.files,s.cfg);return [a.size,a.index,a.forecast,a.errors,a.n,a.total,a.it,a.pue,a.saving,a.cost,a.repeats,a.alerts.length,a.daily.length,...a.risks,...a.candidates.map(c=>c.id)]})))'
with tempfile.TemporaryDirectory() as tmp:
    runner = pathlib.Path(tmp) / "qa.cjs"
    runner.write_text(js, encoding="utf-8")
    results = json.loads(
        subprocess.check_output(
            ["node", str(runner)], input=json.dumps(scenarios).encode()
        )
    )
for i, (state, values) in enumerate(zip(scenarios, results, strict=True)):
    a = analyze(state["files"], state["cfg"], datetime.date(2026, 12, 23))
    e = a["energy"]
    expect = [
        a["size"],
        a["index"],
        a["projected_index"],
        e["excluded"],
        a["quality_n"],
        e["total"],
        e["it"],
        e["pue"],
        e["saving_kwh"],
        e["cost"],
        e["repeats"],
        e["alerts"],
        e["days"],
        *a["risks"].values(),
        *[o["id"] for o in a["candidates"]],
    ]
    assert all(
        math.isclose(x, y, abs_tol=1e-8) for x, y in zip(expect, values, strict=True)
    ), (i, expect, values)
    if i < 4:
        print(i, values[:13])
print("All", len(results), "scenarios match Python.")
