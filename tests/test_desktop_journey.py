"""Authenticated five-turn journeys with independent checks against seeded business data."""
from collections import deque
from datetime import date, timedelta
import secrets

import pytest
from sqlalchemy import select

from app import auth
from app.config import settings
from app.models import DailyMetric, InventoryItem, Store
from app.services.scheduling import compute_advice


@pytest.fixture
def login(client, db, monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(auth, "_attempts", deque())

    def start(role, scope, path):
        credentials = dict(username=secrets.token_hex(8), password=secrets.token_urlsafe(20))
        auth.provision(db, **credentials, role=role, value=scope)
        token = client.post("/api/auth/login", json=credentials).json()["access_token"]
        sid = secrets.token_hex(12)

        def ask(q):
            response = client.post(path, headers={"Authorization":"Bearer "+token},
                                   json=dict(query=q, session_id=sid))
            assert response.status_code == 200
            result = response.json()
            assert result["hit"], result["answer_md"]
            assert result["session_id"] == sid
            return result
        return ask
    return start


def regional_data(db, region, day):
    dates = [day - timedelta(weeks=n) for n in range(5)]
    rows = db.scalars(select(DailyMetric).join(Store, Store.id == DailyMetric.store_id)
                      .where(Store.region == region, DailyMetric.biz_date.in_(dates)))
    amounts = {}
    for row in rows:
        amounts.setdefault(row.store_id, {})[row.biz_date] = row.revenue
    changes = {store: data[day]*4/sum(data[d] for d in dates[1:])-1 for store,data in amounts.items()}
    lowest = min(changes, key=changes.get)
    assert changes[lowest] < 0
    return lowest, sum(data[day] for data in amounts.values())


@pytest.mark.parametrize("path", ["/api/qa/ask", "/api/workflows/run"])
@pytest.mark.parametrize("role", ["manager", "ops"])
def test_journey(db, login, latest_date, path, role):
    home = db.get(Store,"S0001")
    ops = role == "ops"
    ask = login(role, home.region if ops else home.id, path)
    if ops:
        expected, total = regional_data(db, home.region, latest_date)
        first = ask("昨天哪家店营业额下降最多？")
        assert first["parsed"]["selected_store"] == expected
        shop = db.get(Store,expected)
    else:
        shop = home
        first = ask("昨天本店营业额是多少")
    revenue = db.scalar(select(DailyMetric.revenue).filter_by(store_id=shop.id,biz_date=latest_date))
    diagnosis = ask("为什么下降？" if ops else "昨天本店有哪些异常？")
    assert "经营异动诊断" in diagnosis["answer_md"]
    stock = ask("这家店的库存情况怎么样？")
    items = db.scalars(select(InventoryItem).filter_by(store_id=shop.id))
    expected_stock = {i.ingredient: (f"{i.stock_qty:g} {i.unit}", str(i.updated_date)) for i in items}
    assert expected_stock
    assert {r["item"]:(r["stock"],r["day"]) for r in stock["table"]["rows"]} == expected_stock
    assert all(r["store"] == shop.name for r in stock["table"]["rows"])
    plan = ask("明天应该怎么安排人员？")
    tomorrow = date.today()+timedelta(days=1)
    assert str(tomorrow) in plan["answer_md"]
    advice = compute_advice(db, shop, tomorrow, use_llm=False)
    for shift in advice["shifts"]:
        assert f"{shift['name']}（{shift['time']}）建议 {shift['suggested']} 人" in plan["answer_md"]
    buys = [f"{x['ingredient']} {x['suggested_purchase']:g}{x['unit']}"
            for x in advice["purchase"] if x["suggested_purchase"] > 0]
    assert plan["answer_md"].endswith("、".join(buys) or "暂无需要补货的食材")
    report = ask("帮我生成一份经营复盘")
    assert "覆盖门店：1 家" in report["answer_md"]
    for answer in (first,diagnosis,report):
        assert answer["parsed"]["date_range"]["end"] == str(latest_date)
        assert shop.name in answer["answer_md"] and f"¥{revenue:,.2f}" in answer["answer_md"]
    if ops:
        region = ask("帮我生成整个区域的经营复盘")
        assert not region["parsed"]["selected_store"]
        assert f"¥{total:,.2f}" in region["answer_md"]


@pytest.mark.parametrize("path", ["/api/qa/ask", "/api/workflows/run"])
def test_history_day_not_replaced_by_shift_target(db, login, latest_date, path):
    ask = login("ops", db.get(Store, "S0001").region, path)
    first = ask("前天S0001营业额是多少")
    assert first["parsed"]["date_range"]["end"] == str(latest_date - timedelta(days=1))
    ask("明天应该怎么安排人员？")
    report = ask("帮我生成一份经营复盘")
    assert report["parsed"]["date_range"] == first["parsed"]["date_range"]
    assert report["parsed"]["selected_store"] == "S0001"
