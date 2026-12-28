"""Regression cases for the public demo and sync contract."""
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app.integrations.schemas import SyncRequest


@pytest.mark.parametrize("params", [
    {"storeid": "S0001"},
    {"source": "sales"},
    {"store_id": "  "},
    {"sync_type": "manual", "start_date": date.today()},
    {"sync_type": "manual", "start_date": date.today(), "end_date": date.today()+timedelta(days=1)},
    {"sync_type": "manual", "start_date": date.today()-timedelta(days=366), "end_date": date.today()},
])
def test_sync_rejects_invalid_scope(params):
    with pytest.raises(ValidationError):
        SyncRequest(**params)


@pytest.mark.parametrize("question", ["昨天S0001营业额是多少", "S0001明天排班和备货", "查询S0001当前库存"])
def test_workflow_timing(client, question):
    result = client.post("/api/workflows/run", json={"query":question}).json()
    assert result["status"] == "success"
    timings = result["timings"]
    assert set(timings) == {"context", "rules", "execution"}
    assert min(timings.values()) >= 0
    assert abs(sum(timings.values()) - result["latency_ms"]) < 0.55


def test_store_cannot_query_other_store(client):
    response = client.post("/api/workflows/run", json={
        "query":"查S0002昨天营业额", "role":"manager",
        "scope":{"type":"store", "value":"S0001"},
    })
    assert response.status_code == 403

