import json
import runpy
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


validate, save, resolve, build, answer = map(node, (
    "02_validate_params", "13D_memory", "12A_resolve", "13E1_schedule", "13E3_answer"))


def chain(c, store="S0145", today="2026-12-23", cutoff="2026-12-19", target="2026-12-24"):
    ctx = ("ops", "region", "华东", today, cutoff)
    p = dict(intent="diagnose", tasks=["diagnose"], metrics=["revenue"], date_start=cutoff,
             date_end=cutoff, store_id=store, dimension="store", permission_conflict=False,
             need_clarification=False, region="华东", role="ops", scope_type="region", scope_value="华东")
    m = save(json.dumps(p), "ok", store, today, cutoff)["next_memory"]
    q = resolve("明天怎么排班？", m, *ctx)["resolved_query"]
    assert store in q and "明天" in q
    p.update(intent="schedule", tasks=["schedule"], date_start="", date_end="", target_date="")
    raw = validate(json.dumps(p), q, *ctx)["params"]
    req = build(raw, today, cutoff)["request_body"]
    payload = json.loads(req)
    assert payload["target_date"] == target
    r = c.post("schedule", json=payload)
    result = answer(r.status_code, r.text, req)
    assert result["status"] == "ok" and result["store_id"] == store, result
    m = save(raw, "ok", store, today, cutoff)["next_memory"]
    assert target in resolve("排班呢？", m, *ctx)["resolved_query"]
    later = resolve("后天怎么排班？", m, *ctx)["resolved_query"]
    assert store in later and "后天" in later and target not in later
    assert resolve("备货呢？", m, *ctx)["resolved_query"] == f"请给 {store} 生成{target}的备货建议"
    assert store not in resolve("排班呢？", m, "ops", "region", "华南", today, cutoff)["resolved_query"]
    assert not save(raw, "error", store, today, cutoff)["next_memory"]
    assert answer(200, r.text, json.dumps(dict(payload, target_date=cutoff)))["status"] == "error"
    assert build(json.dumps(dict(json.loads(raw), scope_type="store", scope_value="X")), today, cutoff)["status"] == "stop"
    assert build(json.dumps(dict(json.loads(raw), target_date=cutoff)), today, cutoff)["status"] == "stop"
    return result["answer"]


def test_schedule(client, db, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        body = dict(region="华东", store_id="S0145", target_date=str(latest_date+timedelta(days=1)),
                    data_end=str(latest_date))
        assert c.post("schedule", json=body).status_code == 401
        c.headers["Authorization"] = "Bearer test-only"
        assert c.post("schedule", json=dict(body, store_id="S9999")).status_code == 403
        assert c.post("schedule", json=dict(body, data_end="2020-01-01")).status_code == 422
        assert c.post("schedule", json=dict(body, scope_type="group")).status_code == 422
        from app.models import Store
        body["store_id"] = db.query(Store).filter_by(region="华东").first().id
        for days in (0, 22):
            assert c.post("schedule", json=dict(body, target_date=str(latest_date+timedelta(days=days)))).status_code == 422
        chain(c, body["store_id"], str(latest_date), str(latest_date), body["target_date"])
