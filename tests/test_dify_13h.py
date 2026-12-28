import json
import runpy
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


validate, plan, answer, resolve = map(node, (
    "02_validate_params", "13H1_plan", "13H3_answer", "12A_resolve"))
ALL = ["metric_rank", "diagnose", "schedule", "inventory"]


def prepare(tasks=ALL, store="", day="2026-12-17", today="2026-12-23", cutoff="2026-12-19", **kw):
    p = dict(intent="multi_task", tasks=tasks, store_id=store, metrics=["revenue"],
             dimension="store", rank_by="change", sort="asc", limit=1, date_start=day,
             date_end=day, target_date="", permission_conflict=False, need_clarification=False)
    p.update(kw)
    q = store or "华东区"
    if "metric_rank" in tasks or "diagnose" in tasks:
        q += "在" + day + ("哪家营业额降幅最大" if "metric_rank" in tasks else "的营业额") + "，为什么下降？"
    if "schedule" in tasks or "inventory" in tasks:
        q += "给该店明天排班和备货"
    ctx = ("ops", "region", "华东", today, cutoff)
    checked = validate(json.dumps(p), q, *ctx)
    assert checked["status"] == "ok", checked["message"]
    raw = checked["params"]
    return plan(raw, today, cutoff), raw, ctx


def chain(c):
    results = []
    for tasks, store in [(ALL, ""), (ALL[:2], ""), (ALL[2:], "S0145"), (ALL[1:], "S0145")]:
        built, raw, ctx = prepare(tasks, store)
        req = built["request_body"]
        r = c.post("multi_task", json=json.loads(req))
        out = answer(r.status_code, r.text, req, raw)
        assert out["status"] == "ok" and out["store_id"] == "S0145", out
        m = out["next_memory"]
        if "diagnose" in tasks:
            assert "2026-12-17" in resolve("为什么下降？", m, *ctx)["resolved_query"]
        if "schedule" in tasks:
            assert "2026-12-24" in resolve("备货呢？", m, *ctx)["resolved_query"]
            pair = resolve("排班和备货呢？", m, *ctx)["resolved_query"]
            assert "S0145" in pair and "2026-12-24" in pair
        results.append(out["answer"])
    return results


def test_invalid_plans():
    for fields in (dict(limit=3), dict(store="S0001"), dict(tasks=ALL[2:]),
                   dict(tasks=["review", "schedule"], store="S0001"), dict(sort="desc")):
        assert prepare(**fields)[0]["status"] == "stop"


def test_multi(client, db, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    from app.models import Store
    from app.services import multi_task as service
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    outside = db.query(Store).filter(Store.region != "华东").first().id
    day = str(latest_date)
    built, raw, ctx = prepare(ALL[::-1], day=day, today=day, cutoff=day)
    req = built["request_body"]
    body = json.loads(req)
    original = service.execute
    calls = []

    def record(db, tool, params, scope):
        calls.append((tool, params.store_id))
        return original(db, tool, params, scope)

    monkeypatch.setattr(service, "execute", record)
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        assert c.post("multi_task", json=body).status_code == 401
        c.headers["Authorization"] = "Bearer test-only"
        for change in (dict(scope_type="group"), dict(tasks=["schedule"]*2), dict(store_id=outside),
                       dict(target_date=str(latest_date+timedelta(days=22))), dict(tasks=["diagnose", "review"])):
            assert c.post("multi_task", json=dict(body, **change)).status_code == 422
        assert c.post("multi_task", json=dict(body, tasks=ALL[2:], store_id=outside, history=None)).status_code == 403
        calls.clear()
        r = c.post("multi_task", json=body)
        out = answer(r.status_code, r.text, req, raw)
        assert out["status"] == "ok", out
        sid = out["store_id"]
        assert calls == [("metrics/rank", ""), ("diagnosis", sid), ("schedule", sid), ("inventory", sid)]
        assert sid in resolve("库存呢？", out["next_memory"], *ctx)["resolved_query"]
        assert not answer(403, "", req, raw)["next_memory"]
        for rank, code in [({"hit": False}, "no_decline"), ({"hit": True, "facts": {"top": [{}], "unique_first": False}}, "tie")]:
            monkeypatch.setattr(service, "execute", lambda *args: rank)
            resp = c.post("multi_task", json=body)
            assert resp.json()["code"] == code
            assert not answer(200, resp.text, req, raw)["next_memory"]
        monkeypatch.setattr(service, "execute", lambda db, tool, *a: {"hit": False} if tool == "inventory" else original(db, tool, *a))
        partial = c.post("multi_task", json=body)
        out = answer(200, partial.text, req, raw)
        assert out["status"] == "partial" and not out["next_memory"]
        assert "排班建议" in out["answer"] and "未完成备货" in out["answer"]
