"""Synthetic, offline evaluation. No Square or Dify credentials required."""
import json
from datetime import timedelta
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations.square import Sandbox, stamp
from app.services.llm import llm_gateway
from app.services.square_snapshot import timestamp
from app.services.square_ledger import sync, Payment
from app.services.square_qa import answer


def test_month_replay_and_followups(tmp_path):
    start = timestamp("2025-12-01T00:00:00Z")
    end = start + timedelta(days=31)
    loc = "TESTMONTH"
    documents = {"payments": [], "refunds": []}
    for day in range(31):
        for i in range(120):
            updated = stamp(start + timedelta(days=day, minutes=i+30))
            pid = f"p{day}_{i}"
            payment = dict(id=pid, status="COMPLETED", location_id=loc, order_id="o"+pid,
                           created_at=updated, updated_at=updated,
                           amount_money=dict(amount=1000+day, currency="USD"))
            if i % 12 == 0:
                payment.update(refunded_money=dict(amount=200, currency="USD"), refund_ids=["r"+pid])
                documents["refunds"].append(dict(id="r"+pid, payment_id=pid, location_id=loc,
                    status="COMPLETED", updated_at=updated, amount_money=payment["refunded_money"]))
            documents["payments"].append(payment)

    def handle(req):
        path = req.url.path[4:]
        if path == "locations":
            payload = {"locations":[dict(id=loc, currency="USD", country="US", status="ACTIVE", timezone="UTC")]}
        elif path.startswith("orders/"):
            payload = {"order": dict(id=path[7:], location_id=loc, state="COMPLETED",
                                      line_items=[dict(quantity="1")])}
        elif path == "inventory/counts/batch-retrieve":
            payload = {"counts": [dict(catalog_object_id="V", location_id=loc, state="IN_STOCK", quantity="80")]}
        else:
            params = req.url.params
            subset = [row for row in documents[path] if params["updated_at_begin_time"] <=
                      row["updated_at"] < params["updated_at_end_time"]]
            offset = int(params.get("cursor", "0"))
            payload = {path: subset[offset:offset+100]}
            if len(subset) > offset + 100:
                payload["cursor"] = str(offset + 100)
        return httpx.Response(200, json=payload)

    engine = create_engine("sqlite:///" + (tmp_path / "month.db").as_posix())
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        api = Sandbox(client, loc)
        first = sync(engine, api, start, end)
        replay = sync(engine, api, until=end, replay_from=start)
    assert first["daily"] == replay["daily"] and len(replay["daily"]) == 31
    assert replay["recent_runs"][0]["unchanged"] == 3720
    assert replay["summary"] == dict(payments=3720, paid_orders=3720, sold=3720, gross_cents=3775800,
                                     refunded_cents=62000, pending_cents=0, net_cents=3713800)
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Payment)) == 3720
        for day in range(1, 32):
            q = f"2025-12-{day:02}净收款多少？" if day == 1 else f"那2025-12-{day:02}呢？"
            result = answer(db, loc, q, "test-month")
            assert result["metric"] == "net_cents" and result["value"] == 120*(999+day)-2000
            assert result["business_date"] == f"2025-12-{day:02}"
    engine.dispose()


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(settings, "dify_api_key", "mock")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid")
    monkeypatch.setattr(llm_gateway, "_retry_at", 0)
    call = Mock(return_value=json.dumps({"metric":"net_cents","plan":"gross_minus_refunds"}))
    monkeypatch.setattr(llm_gateway, "_call_dify", call)
    monkeypatch.setattr("app.services.square_qa.report", lambda db, loc: {
        "timezone":"UTC", "through":"2026-12-31T03:00:00Z", "current_inventory":None,
        "daily":{"2026-12-31":dict(gross_cents=14479,refunded_cents=1997,net_cents=12482)}})
    return call


def ask(q="扣除退款后呢？", enabled=True):
    return answer(None, "LTESTSTORE", q, "mock-square-test", use_dify=enabled)


def test_dify_contract(model):
    got = ask("2026-12-31扣除退款后呢？")
    assert got["provider"] == "dify" and got["value"] == 12482
    assert "$144.79" in got["answer"] and "$124.82" in got["answer"]
    for private in ("LTESTSTORE", "12482", "144.79", "2026-12-31"):
        assert private not in str(model.call_args)


@pytest.mark.parametrize("raw", ["invalid", "[]", '{"metric":"net_cents","plan":"gross_minus_refunds","amount":999}',
                                 '{"metric":"gross_cents","plan":"before_refunds"}',
                                 '{"metric":"net_cents","plan":"wrong"}', '{"metric":[],"plan":"x"}'])
def test_bad_outputs(model, raw):
    model.return_value = raw
    got = ask()
    assert got["provider"] == "rule" and got["fallback_reason"] and got["value"] == 12482


def test_timeout(model):
    model.side_effect = httpx.ReadTimeout("unavailable")
    got = ask()
    assert got["fallback_reason"] == "service_error" and got["value"] == 12482


def test_scope_and_privacy(model):
    assert not ask("其他店净收款")["hit"]
    assert not ask("这个月收入")["hit"]
    assert ask("扣除退款后呢", False)["provider"] == "rule"
    assert ask("查询净额123456789")["fallback_reason"] == "local_only"
    model.assert_not_called()
