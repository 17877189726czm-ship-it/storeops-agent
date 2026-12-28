import json
import runpy
from pathlib import Path


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


validate, rank, parse, save, resolve, build, answer = map(node, (
    "02_validate_params", "13C1_metrics", "13C3_answer", "13D_memory",
    "12A_resolve", "13D1_diagnosis", "13D3_answer"))


def chain(c, day="2026-12-17", today="2026-12-18"):
    ctx = ("ops", "region", "华东", today, day)
    p = dict(intent="metric_rank", tasks=["metric_rank"], metrics=["revenue"], date_start=day,
             date_end=day, dimension="store", rank_by="change", sort="asc", limit=1,
             permission_conflict=False, need_clarification=False)
    raw = validate(json.dumps(p), "昨天华东区哪家店营业额下降最多？", *ctx)["params"]
    req = rank(raw)["request_body"]
    r = c.post("metrics/rank", json=json.loads(req))
    top = parse(r.status_code, r.text, req, "rank")
    fake = r.json()
    fake["data"]["facts"]["unique_first"] = False
    assert not parse(200, json.dumps(fake), req, "rank")["store_id"]
    fake["data"]["facts"]["unique_first"] = True
    fake["data"]["facts"]["top"][0]["changes"]["revenue_chg"] = 1
    assert not parse(200, json.dumps(fake), req, "rank")["store_id"]
    store = top["store_id"]
    assert store
    memory = save(raw, top["status"], store, today, day)["next_memory"]
    q = resolve("为什么下降？", memory, *ctx)["resolved_query"]
    assert store in q and day in q
    assert resolve("备货呢？", memory, *ctx)["resolved_query"] == f"请给 {store} 生成明天的备货建议"
    p.update(intent="diagnose", tasks=["diagnose"], store_id=store)
    raw = validate(json.dumps(p), q, *ctx)["params"]
    req = build(raw)["request_body"]
    r = c.post("diagnosis", json=json.loads(req))
    result = answer(r.status_code, r.text, req)
    assert result["status"] == "ok" and result["store_id"] == store, result
    assert save(raw, "ok", store, today, day)["next_memory"]
    assert not save(raw, "error", store, today, day)["next_memory"]
    assert answer(200, r.text, '{"store_id":"X","date":"X"}')["status"] == "error"
    assert build(json.dumps(dict(json.loads(raw), date_start="2000-01-01")))["status"] == "stop"
    assert build(json.dumps(dict(json.loads(raw), scope_value="华南")))["status"] == "stop"
    return result["answer"]


def test_diagnosis(client, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    from fastapi.testclient import TestClient
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        assert c.post("diagnosis", json={}).status_code == 401
        c.headers["Authorization"] = "Bearer test-only"
        assert c.post("diagnosis", json=dict(region="华南", store_id="S0145", date=str(latest_date))).status_code == 403
        chain(c, str(latest_date), str(latest_date))
