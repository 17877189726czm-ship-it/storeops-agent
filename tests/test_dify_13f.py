import json
import runpy
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


validate, save, resolve, build, answer = map(node, (
    "02_validate_params", "13D_memory", "12A_resolve", "13F1_inventory", "13F3_answer"))


def chain(c, store="S0145", today="2026-12-23", cutoff="2026-12-19", target="2026-12-24"):
    ctx = ("ops", "region", "华东", today, cutoff)
    p = dict(intent="schedule", tasks=["schedule"], target_date=target, store_id=store,
             permission_conflict=False, need_clarification=False, role="ops", region="华东",
             scope_type="region", scope_value="华东", metrics=[], dimension="store")
    m = save(json.dumps(p), "ok", store, today, cutoff)["next_memory"]
    p.update(intent="inventory", tasks=["inventory"])
    replies = []
    for mode, question in [("plan", "备货呢？"), ("stock", "库存呢？")]:
        q = resolve(question, m, *ctx)["resolved_query"]
        assert store in q and (target in q) == (mode == "plan")
        p["target_date"] = target if mode == "plan" else ""
        raw = validate(json.dumps(p), q, *ctx)["params"]
        req = build(raw, today, cutoff)["request_body"]
        payload = json.loads(req)
        assert payload["mode"] == mode
        r = c.post("inventory", json=payload)
        out = answer(r.status_code, r.text, req)
        assert out["status"] == "ok" and out["store_id"] == store, out
        replies.append(out["answer"])
        assert not answer(200, r.text, json.dumps(dict(payload, store_id="X")))["store_id"]
        m = save(raw, out["status"], store, today, cutoff)["next_memory"]
        assert json.loads(m)["target"] == p["target_date"]
        assert not save(raw, "error", store, today, cutoff)["next_memory"]
        if mode == "plan":
            assert target in resolve("排班呢？", m, *ctx)["resolved_query"]
        assert build(json.dumps(dict(json.loads(raw), scope_value="华南")), today, cutoff)["status"] == "stop"
    return replies


def test_inventory(client, db, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    from app.models import Store
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    store = db.query(Store).filter_by(region="华东").first().id
    outside = db.query(Store).filter(Store.region != "华东").first().id
    day = str(latest_date)
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        body = dict(mode="stock", store_id=store, region="华东", data_end=day)
        assert c.post("inventory", json=body).status_code == 401
        c.headers["Authorization"] = "Bearer test-only"
        assert c.post("inventory", json=dict(body, store_id=outside)).status_code == 403
        for fields in (dict(data_end="2000-01-01"), dict(mode="plan"), dict(target_date=day),
                       dict(mode="plan", target_date=day), dict(scope_type="group"),
                       dict(mode="plan", target_date=str(latest_date+timedelta(days=22)))):
            assert c.post("inventory", json=dict(body, **fields)).status_code == 422
        rows = c.post("inventory", json=dict(body, query="鲜牛肉库存")).json()["data"]["rows"]
        assert len(rows) == 1 and rows[0]["item"] == "鲜牛肉"
        chain(c, store, day, day, str(latest_date+timedelta(days=1)))
