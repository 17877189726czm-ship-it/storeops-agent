from datetime import timedelta
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.integrations.square import Sandbox, stamp
from app.services.square_ledger import sync, report, SyncLog, Payment, install
from app.services.square_snapshot import timestamp, SquareSnapshot

START = timestamp("2026-01-01T00:00:00Z")
DAY = timedelta(days=1)
LOC = "SHOP"


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine("sqlite:///" + (tmp_path / "ledger.db").as_posix())
    yield engine
    engine.dispose()


def pay(pid="p", amount=2096):
    return dict(location_id=LOC, id=pid, order_id="o", created_at=stamp(START+DAY/2),
                updated_at=stamp(START+DAY/2), amount_money=dict(amount=amount, currency="USD"),
                status="COMPLETED", card_details={"do_not_store": True})


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setattr("app.integrations.square.time.sleep", lambda n: None)
    data = dict(payments=[pay()], refunds=[], paths=[], errors=[], pages={}, stock="462")

    def mock(req):
        assert req.url.host == "connect.squareupsandbox.com"
        path = req.url.path[4:]
        data["paths"].append(path)
        q = req.url.params
        if data["errors"]:
            return httpx.Response(data["errors"].pop(0))
        if path == "locations":
            obj = dict(locations=[dict(id=LOC, country="US", currency="USD", status="ACTIVE", timezone="UTC")])
        elif path == "inventory/counts/batch-retrieve":
            assert req.method == "POST"
            obj = dict(counts=[dict(state="IN_STOCK", location_id=LOC, catalog_object_id="v",
                                    quantity=data["stock"])])
        elif path in ("payments", "refunds"):
            assert q["location_id"] == LOC
            obj = {path: [r for r in data[path] if q["updated_at_begin_time"] <= r["updated_at"]
                          <= q["updated_at_end_time"]]}
            if path == "payments" and data["pages"]:
                obj = data["pages"][q.get("cursor", "first")]
        elif path == "orders/o":
            obj = dict(order=dict(id="o", location_id=LOC, state="COMPLETED", line_items=[{"quantity": "2"}]))
        elif path == "payments/p":
            obj = dict(payment=data["payments"][0])
        elif path.startswith("refunds/"):
            obj = dict(refund=next(r for r in data["refunds"] if r["id"] == path.split("/")[1]))
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=obj)

    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        yield Sandbox(client, LOC), data


def test_replay_pagination_split_tender(db_engine, feed):
    api, data = feed
    data["pages"] = {"first": {"payments": [pay()], "cursor": "abc"},
                     "abc": {"payments": [pay(), pay("q", 400)]}}
    first = sync(db_engine, api, START, START+DAY)
    assert first["summary"]["gross_cents"] == 2496
    assert first["summary"]["paid_orders"] == 1 and first["summary"]["sold"] == 2
    second = sync(db_engine, api, until=START+DAY)
    assert first["daily"] == second["daily"]
    assert second["recent_runs"][0]["unchanged"] == 2
    with Session(db_engine) as db:
        assert all("card_details" not in str(r) for r in db.scalars(select(Payment.payload)))


def test_late_refund_pending_then_completed(db_engine, feed):
    api, data = feed
    sync(db_engine, api, START, START+DAY)
    p = data["payments"][0]
    p["refund_ids"] = ["r"]
    data["refunds"] = [dict(id="r", payment_id="p", status="PENDING", amount_money=dict(
        amount=399, currency="USD"), updated_at=stamp(START+1.5*DAY), location_id=LOC)]
    pending = sync(db_engine, api, until=START+2*DAY)
    assert pending["summary"]["pending_cents"] == 399 and pending["summary"]["net_cents"] == 2096
    p["refunded_money"] = dict(amount=399, currency="USD")
    data["refunds"][0].update(status="COMPLETED", updated_at=stamp(START+2.5*DAY))
    final = sync(db_engine, api, until=START+3*DAY)
    assert final["daily"]["2026-01-01"]["net_cents"] == 1697
    assert final["summary"]["pending_cents"] == 0
    assert "payments/p" in data["paths"]


def test_recover_window(db_engine, feed):
    api, data = feed
    real = api.fetch
    api.fetch = Mock(side_effect=[real(START, START, START+DAY, "UTC"), RuntimeError("stop")])
    with pytest.raises(RuntimeError):
        sync(db_engine, api, START, START+2*DAY)
    with Session(db_engine) as db:
        result = report(db, LOC)
        assert result["through"] == stamp(START+DAY)
        assert result["recent_runs"][0]["status"] == "failed"
    api.fetch = real
    result = sync(db_engine, api, until=START+2*DAY)
    assert result["recent_runs"][0]["start"] == stamp(START+DAY-timedelta(minutes=5))
    assert result["summary"]["payments"] == 1


def test_network_retry_and_unauthorized(db_engine, feed):
    api, data = feed
    data["errors"] = [429, 503]
    result = sync(db_engine, api, START, START+DAY)
    assert result["recent_runs"][0]["retries"] == 2
    data["errors"] = [401]
    with pytest.raises(RuntimeError, match="401"):
        sync(db_engine, api, until=START+2*DAY)
    assert api.retries == 2


@pytest.mark.parametrize("bad", ["loop", "other", "mismatch"])
def test_bad_data_rolls_back(db_engine, feed, bad):
    api, data = feed
    if bad == "loop":
        data["pages"] = {"first": {"cursor": "first"}}
    elif bad == "other":
        data["payments"][0]["location_id"] = "OTHER"
    else:
        data["payments"][0]["refunded_money"] = dict(amount=1, currency="USD")
    with pytest.raises(ValueError):
        sync(db_engine, api, START, START+DAY)
    with Session(db_engine) as db:
        assert report(db, LOC) is None
        assert db.scalar(select(SyncLog)).details["status"] == "failed"


def test_inventory_only(db_engine, feed):
    api, data = feed
    sync(db_engine, api, START, START+DAY)
    data["stock"] = "459"
    got = sync(db_engine, api, until=START+2*DAY)
    assert got["current_inventory"]["balances"]["v"] == "459"
    assert got["recent_runs"][0]["received"] == 0
    assert data["paths"].count("orders/o") == 1


def test_cross_check_rolls_back_then_api(db_engine, feed):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db
    api, data = feed
    install(db_engine)
    with Session(db_engine) as db, db.begin():
        db.add(SquareSnapshot(location_id=LOC, batch_id="phase5", payload={"transactions": [
            dict(payment_id="p", order_id="o", gross_cents=2096, paid_at=stamp(START+DAY/2))]}))
    data["payments"] = [pay("q")]
    with pytest.raises(ValueError, match="漏单"):
        sync(db_engine, api, START, START+DAY)
    with Session(db_engine) as db:
        assert db.scalar(select(Payment)) is None
        assert report(db, LOC) is None
    data["payments"] = [pay()]
    sync(db_engine, api, START, START+DAY)
    got = sync(db_engine, api, until=START+DAY, replay_from=START)
    assert got["recent_runs"][0]["verified"] == 1
    assert got["recent_runs"][0]["unchanged"] == 1
    def isolated():
        with Session(db_engine) as db:
            yield db
    app.dependency_overrides[get_db] = isolated
    try:
        url = "/api/sync/square/SHOP/ledger"
        assert TestClient(app, client=("127.0.0.1", 8888)).get(url).json() == got
        assert TestClient(app).get(url).status_code == 403
    finally:
        app.dependency_overrides.pop(get_db)
