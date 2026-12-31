import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.main import app
from app.services.square_snapshot import SquareSnapshot, transaction
from scripts import sync_square as sync
from scripts.seed_square_sandbox import item
from scripts.square_sales import BATCH, MENU, key, money, plan


@pytest.fixture
def sample(tmp_path):
    loc = "LOC"
    ids = {s: "V" + s for s in MENU}
    state = dict(location=loc, variations=ids, batch=key([loc, BATCH, ids, list(plan())]),
                 result=dict(issues=[], paid_orders=6, sold=21, gross_cents=14479,
                             refunded_cents=1997, pending_cents=0, net_cents=12482), ids={})
    site = dict(id=loc, status="ACTIVE", currency="USD", country="US", timezone="UTC")
    docs = {"locations": {"locations": [site]}, "catalog/list": {"objects": []},
            "inventory/counts/batch-retrieve": {"counts": []}}
    stock = {s: qty for s, (_, _, qty) in MENU.items()}
    for sku in ids:
        obj = item(sku, loc)
        obj["item_data"]["variations"][0]["id"] = ids[sku]
        docs["catalog/list"]["objects"].append(obj)
    for n, (ref, basket, total, back) in enumerate(plan()):
        stamp = f"2026-12-{30 if n < 2 else 31}T00:31:24Z"
        order = dict(id=f"o{n}", location_id=loc, reference_id=ref, state="COMPLETED",
                     total_money=money(total), line_items=[])
        for s, qty in basket.items():
            order["line_items"].append(dict(catalog_object_id=ids[s], quantity=str(qty)))
            stock[s] -= qty
        payment = dict(id=f"p{n}", location_id=loc, reference_id=ref, order_id=order["id"],
                       status="COMPLETED", amount_money=money(total), created_at=stamp,
                       card_details={"sensitive": True})
        resources = {"order": order, "payment": payment}
        if back:
            payment["refunded_money"] = money(back)
            resources["refund"] = dict(id=f"r{n}", payment_id=payment["id"], location_id=loc,
                                       amount_money=money(back), status="COMPLETED", created_at=stamp)
        for kind, data in resources.items():
            state["ids"][ref + "/" + kind] = data["id"]
            docs[kind + "s/" + data["id"]] = {kind: data}
    for sku, qty in stock.items():
        docs["inventory/counts/batch-retrieve"]["counts"].append(dict(
            catalog_object_id=ids[sku], state="IN_STOCK", location_id=loc, quantity=str(qty)))

    def dispatch(req):
        assert req.url.host == "connect.squareupsandbox.com"
        path = req.url.path.removeprefix("/v2/")
        assert req.method == ("POST" if path == "inventory/counts/batch-retrieve" else "GET")
        return httpx.Response(200, json=docs[path])

    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf8")
    with httpx.Client(transport=httpx.MockTransport(dispatch)) as client:
        yield client, sync.manifest(path, loc), docs


def test_replay_and_api(sample, tmp_path):
    client, state, docs = sample
    engine = create_engine("sqlite:///" + (tmp_path / "square.db").as_posix())
    data = sync.fetch(client, state)
    assert data["summary"]["net_cents"] == 12482
    assert data["daily"]["2026-12-30"]["gross_cents"] == 4492
    assert sum(i["on_hand"] for i in data["inventory"].values()) == 462
    assert "card_details" not in json.dumps(data)
    sync.persist(engine, data)
    sync.persist(engine, sync.fetch(client, state))
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(SquareSnapshot)) == 1
        def override():
            yield db
        app.dependency_overrides[get_db] = override
        try:
            url = "/api/sync/square/LOC/" + BATCH
            local = TestClient(app, client=("127.0.0.1", 8080))
            response = local.get(url)
            assert response.status_code == 200, response.text
            assert response.json()["summary"] == data["summary"]
            assert response.headers["cache-control"] == "no-store"
            assert local.get(url.replace("LOC", "unknown")).status_code == 404
            assert TestClient(app).get(url).status_code == 403
        finally:
            app.dependency_overrides.pop(get_db)
    engine.dispose()


@pytest.mark.parametrize("path,kind,field,bad", [
    ("payments/p0", "payment", "amount_money", dict(amount=2096, currency="CNY")),
    ("orders/o0", "order", "location_id", "OTHER"),
    ("refunds/r5", "refund", "payment_id", "p0"),
    ("payments/p4", "payment", "refunded_money", money(0)),
    ("payments/p1", "payment", "created_at", "2026-12-31T00:00:00"),
    ("orders/o2", "order", "total_money", money(9999)),
])
def test_inconsistent_data_rejected(sample, path, kind, field, bad):
    client, state, docs = sample
    docs[path][kind][field] = bad
    with pytest.raises(ValueError):
        sync.fetch(client, state)


def test_pending_and_cross_day(sample):
    client, state, docs = sample
    payment = docs["payments/p4"]["payment"]
    payment.pop("refunded_money")
    refund = docs["refunds/r4"]["refund"]
    refund.update(status="PENDING", created_at="2027-01-01T00:00:00Z")
    row = transaction(docs["locations"]["locations"][0], payment["reference_id"],
                      docs["orders/o4"]["order"], payment, refund,
                      {v: s for s, v in state["variations"].items()})
    assert row["pending_cents"] == 399 and row["net_cents"] == 2597
    assert row["business_date"] == "2026-12-31"
    with pytest.raises(RuntimeError):
        sync.fetch(client, state)


def test_login_required(monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert TestClient(app).get("/api/sync/square/LOC/" + BATCH).status_code == 401


def test_location_date_not_machine_date(sample):
    client, state, docs = sample
    docs["locations"]["locations"][0]["timezone"] = "America/Los_Angeles"
    result = sync.fetch(client, state)
    assert result["daily"]["2026-12-29"]["paid_orders"] == 2
    assert result["daily"]["2026-12-30"]["paid_orders"] == 4


def test_failed_replace_keeps_previous_snapshot(sample, tmp_path, monkeypatch):
    from app.services import square_snapshot
    client, state, docs = sample
    engine = create_engine("sqlite:///" + (tmp_path / "rollback.db").as_posix())
    data = sync.fetch(client, state)
    sync.persist(engine, data)
    original = square_snapshot.store
    def fail_after_flush(db, payload):
        original(db, payload)
        raise RuntimeError("interrupted")
    monkeypatch.setattr(square_snapshot, "store", fail_after_flush)
    with pytest.raises(RuntimeError, match="interrupted"):
        sync.persist(engine, dict(data, synced_at="not-committed"))
    with Session(engine) as db:
        assert db.get(SquareSnapshot, ("LOC", BATCH)).payload == data
    engine.dispose()
