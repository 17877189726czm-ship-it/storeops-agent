import json
import runpy
from pathlib import Path

from fastapi.testclient import TestClient


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


validate, save, resolve, build, answer = map(node, (
    "02_validate_params", "13D_memory", "12A_resolve", "13G1_review", "13G3_answer"))


def chain(c, store="S0145", today="2026-12-23", cutoff="2026-12-19", day="2026-12-17"):
    ctx = ("ops", "region", "华东", today, cutoff)
    base = dict(intent="review", tasks=["review"], permission_conflict=False, need_clarification=False)
    results = []
    for sid, period in [(store, "daily"), (store, "weekly"), ("", "daily"), ("", "weekly")]:
        p = dict(base, store_id=sid)
        if period == "daily":
            p.update(date_start=day, date_end=day)
        q = (sid or "华东区") + ("在"+day+"的经营日报" if period == "daily" else "最近7天经营周报")
        checked = validate(json.dumps(p), q, *ctx)
        assert checked["status"] == "ok", checked["message"]
        raw = checked["params"]
        built = build(raw, today, cutoff)
        assert built["status"] == "ok", built["message"]
        req = built["request_body"]
        payload = json.loads(req)
        assert payload["period"] == period and payload["store_id"] == sid
        r = c.post("review", json=payload)
        out = answer(r.status_code, r.text, req)
        assert out["status"] == "ok" and out["store_id"] == sid, (out, r.text[:100])
        assert "SQLite 演示库" in out["answer"] and out["answer"].count("保持日常经营监控") <= 1
        assert not answer(200, r.text, json.dumps(dict(payload, store_id="S9999")))["store_id"]
        m = save(raw, "ok", sid, today, cutoff)["next_memory"]
        assert bool(m) == bool(sid)
        if sid:
            assert "TOP5" not in out["answer"]
            assert sid in resolve("排班呢？", m, *ctx)["resolved_query"]
            assert sid in resolve("周报呢？", m, *ctx)["resolved_query"]
            why = resolve("为什么下降？", m, *ctx)["resolved_query"]
            assert (sid in why and day in why) == (period == "daily")
        stats = r.json()["data"]["stats"]
        assert all(x["revenue_chg"] > 0 for x in stats["winners"])
        assert all(x["revenue_chg"] < 0 for x in stats["losers"])
        results.append((sid or "华东", stats["start"], stats["end"], stats["store_count"], stats["target"]["revenue"]))
    return results


def test_review_gateway(client, db, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    from app.models import Store, ReviewReport, DailyMetric
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    store = db.query(Store).filter_by(region="华东").first().id
    outside = db.query(Store).filter(Store.region != "华东").first().id
    count = db.query(ReviewReport).count()
    day = str(latest_date)
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        p = dict(region="华东", store_id=store, period="daily", start_date=day, end_date=day, data_end=day)
        assert c.post("review", json=p).status_code == 401
        c.headers["Authorization"] = "Bearer test-only"
        assert c.post("review", json=dict(p, store_id=outside)).status_code == 403
        for change in (dict(period="weekly"), dict(scope_type="group"), dict(data_end="2000-01-01")):
            assert c.post("review", json=dict(p, **change)).status_code == 422
        chain(c, store, day, day, day)
        assert db.query(ReviewReport).count() == count
        first = str(db.query(DailyMetric).filter_by(store_id=store).order_by(DailyMetric.biz_date).first().biz_date)
        assert c.post("review", json=dict(p, start_date=first, end_date=first)).json()["code"] == "incomplete_period"


def test_review_calendar():
    raw = json.dumps(dict(intent="review", tasks=["review"], permission_conflict=False, need_clarification=False))
    ctx = ("ops", "region", "华东", "2026-12-23", "2026-12-19")
    assert validate(raw, "华东区上周经营周报", *ctx)["status"] == "no_data"
    assert validate(raw, "华东区本月经营月报", *ctx)["status"] == "clarify"
    assert validate(raw, "华东区经营日报", "manager", "store", "S0145", *ctx[-2:])["status"] == "denied"
