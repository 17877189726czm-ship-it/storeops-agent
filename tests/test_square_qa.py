import secrets
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from app import auth
from app.config import settings
from app.main import app
from app.services.square_ledger import Progress, Payment, payment_key
from app.services.square_qa import answer
from scripts.accept_square_qa import verify, PATH
from scripts.square_sales import plan, MENU


def seed_qa(db, loc):
    stock = {sku: x[2] for sku, x in MENU.items()}
    for i, (_, items, gross, back) in enumerate(plan()):
        for sku, qty in items.items():
            stock[sku] -= qty
        row = dict(order_id=str(i), business_date="2026-12-31", sold=sum(items.values()),
                   gross_cents=gross, refunded_cents=back, pending_cents=0, net_cents=gross-back)
        db.add(Payment(location=loc, uid=payment_key(loc, str(i)), payload=row))
    db.add(Progress(location=loc, origin="2026-12-31T00:00:00Z", zone="UTC",
                    through="2026-12-31T02:35:28Z", inventory={
                        "read_at": "2026-12-31T02:35:31Z", "balances": stock}))
    db.commit()


@pytest.fixture
def location(db):
    loc = "L" + secrets.token_hex(6).upper()
    seed_qa(db, loc)
    yield loc
    db.query(Payment).filter_by(location=loc).delete()
    db.query(Progress).filter_by(location=loc).delete()
    db.commit()


def test_acceptance(location):
    local = TestClient(app, client=("127.0.0.1", 4444))
    verify(local, location, "2026-12-31")


def test_dates_and_isolation(location, db):
    def ask(q, sid="1"):
        return answer(db, location, q, location + sid, datetime(2026, 12, 31, 8, tzinfo=timezone.utc))
    assert ask("今天收了多少钱？")["value"] == 14479
    assert not ask("那昨天呢？")["hit"]
    assert not ask("退款呢？")["hit"]
    assert ask("退款呢？", "2")["value"] == 1997
    assert ask("那今天呢？")["value"] == 1997
    for q in ("昨日库存", "其他门店收了多少钱", "S0001营业额", "利润多少钱", "本周销量", "12月32日订单", "哪款卖得多"):
        assert not ask(q)["hit"], q
    assert ask("最近交易日收了多少钱？")["value"] == 14479
    assert ask("今天本店的销量")["value"] == 21


def test_local_only(client, location):
    assert location not in client.get(PATH).json()["locations"]
    assert client.post(PATH, json=dict(location_id=location, query="营业额", session_id="s")).status_code == 403


@pytest.mark.parametrize("role", ["manager", "ops"])
def test_grants(client, db, location, monkeypatch, role):
    from app.models import Store
    user, password = secrets.token_hex(8), secrets.token_hex(14)
    scope = "S0001" if role == "manager" else db.get(Store, "S0001").region
    auth.provision(db, user, password, role, scope)
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert client.get(PATH).status_code == 401
    token = client.post("/api/auth/login", json=dict(username=user, password=password)).json()["access_token"]
    headers = {"Authorization": "Bearer " + token}
    assert not client.get(PATH, headers=headers).json()["locations"]
    monkeypatch.setattr(settings, "square_qa_grants", {f"{user}:{role}:{scope}": [location]})
    assert client.get(PATH, headers=headers).json()["locations"] == [location]
    payload = dict(location_id=location, query="营业额", session_id="test")
    assert client.post(PATH, json=payload, headers=headers).json()["value"] == 14479
    payload["location_id"] = "ELSEWHERE"
    assert client.post(PATH, json=payload, headers=headers).status_code == 403
