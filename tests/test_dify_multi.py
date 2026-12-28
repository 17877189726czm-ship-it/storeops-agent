import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate, plan, execute = [runpy.run_path(str(ROOT / name))["main"] for name in
                           ("02_validate_params.py", "11A_plan.py", "11B_execute.py")]
ALL = ["metric_rank", "diagnose", "schedule", "inventory"]


def turn(tasks=ALL, q="昨天华东区哪家门店营业额下降最多，为什么？给该店明天排班和备货",
         manager=False, **kwargs):
    p = dict(intent="multi_task", tasks=tasks, metrics=["revenue"], permission_conflict=False,
             need_clarification=False, date_start="2026-12-17", date_end="2026-12-17",
             target_date="2026-12-19", dimension="store", rank_by="change", sort="asc", limit=1)
    p.update(kwargs)
    auth = ("manager", "store", "S0001") if manager else ("ops", "region", "华东")
    dates = ("2026-12-18", "2026-12-17")
    checked = validate(json.dumps(p), q, *auth, *dates)
    if checked["status"] != "ok":
        return checked
    result = plan(checked["params"], *dates)
    result.pop("summary")
    return execute(**result)


def test_full():
    out = turn(tasks=list(reversed(ALL)))
    assert out["status"] == "ok" and out["store_id"] == "S0013"
    for text in ("40.0%", "量价齐跌型", "排班建议", "备货建议", "2026-12-19"):
        assert text in out["answer"]
    assert out["answer"].count("S0013") == 4


def test_two_tasks():
    out = turn(ALL[:2], "昨天华东区哪家营业额下降最多，为什么？", target_date="")
    assert out["status"] == "ok" and "排班建议" not in out["answer"]
    out = turn(ALL[2:], "明天排班和备货", True, metrics=[], date_start="", date_end="")
    assert out["store_id"] == "S0001" and "排名" not in out["answer"]
    out = turn(ALL[1:3], "诊断 S0007 昨天营业额并给明天排班")
    assert "客单价下滑型" in out["answer"] and "备货建议" not in out["answer"]


@pytest.mark.parametrize("kwargs", [
    dict(manager=True), dict(q="给 S0007 明天排班和备货", manager=True, tasks=ALL[2:]),
    dict(target_date="2026-12-17"), dict(rank_by="value"), dict(tasks=["review", "inventory"]),
    dict(tasks=["schedule", "schedule"]), dict(date_start="2026-12-16"), dict(limit=3)
])
def test_stop(kwargs):
    out = turn(**kwargs)
    assert out["status"] in ("denied", "stop") and not out.get("answer")


def test_bundle():
    build = runpy.run_path(str(ROOT.parent / "scripts/build_dify_multi.py"))["build"]
    assert build() == (ROOT / "11B_execute.py").read_text(encoding="utf-8")
