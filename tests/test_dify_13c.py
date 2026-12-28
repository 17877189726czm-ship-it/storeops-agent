import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate, build, answer = [runpy.run_path(str(ROOT / name))["main"] for name in
                           ("02_validate_params.py", "13C1_metrics.py", "13C3_answer.py")]


def plan(op, start="2026-12-17", end="2026-12-17", **kw):
    intent = "metric_" + op
    p = dict(intent=intent, tasks=[intent], metrics=["revenue"], date_start=start, date_end=end,
             dimension="store", rank_by="change", sort="asc", limit=1,
             permission_conflict=False, need_clarification=False)
    p.update(kw)
    out = validate(json.dumps(p), "华东区营业额", "ops", "region", "华东", "2026-12-18", "2026-12-17")
    assert out["status"] == "ok"
    return build(out["params"])


@pytest.mark.parametrize("op", ["rank", "trend", "compare"])
def test_gateway(op, client, latest_date, monkeypatch):
    from app.config import settings
    from app.dify_metrics_gateway import app
    from fastapi.testclient import TestClient
    from datetime import timedelta
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    p = json.loads(plan(op, "2026-12-11", rank_by="value", sort="desc")["request_body"])
    p.update(start_date=str(latest_date-timedelta(days=6)), date=str(latest_date))
    with TestClient(app) as c:
        r = c.post("/api/tools/metrics/"+op, json=p, headers={"Authorization": "Bearer test-only"})
    assert answer(r.status_code, r.text, json.dumps(p), op)["status"] == "ok"


def test_reject():
    assert plan("trend")["status"] == "stop"
    assert plan("rank", store_id="S0001")["status"] == "stop"
    assert plan("rank", condition={"operator": "<", "value": 0})["status"] == "stop"
    assert plan("query")["status"] == "stop"
    assert answer(403, "", "", "trend")["status"] == "error"
    assert answer(200, "invalid", "", "compare")["status"] == "error"
