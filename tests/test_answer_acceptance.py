"""两条用户问数入口共用同一套独立断言。"""
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.models import DailyMetric, Store
from app.services import workflows

LOCAL = "/api/workflows/run?local_only=true"
STANDARD = "/api/qa/ask"


@pytest.fixture(params=[LOCAL, STANDARD], ids=["local", "standard"])
def ask(client, request):
    sid = uuid4().hex

    def send(q, store="S0001", code=200):
        r = client.post(request.param, json=dict(query=q, role="manager",
            scope=dict(type="store", value=store), session_id=sid))
        assert r.status_code == code, r.text[:150]
        return r.json()
    return send


def metric(db, day, store="S0001"):
    return db.scalar(select(DailyMetric).filter_by(biz_date=day, store_id=store))


def verify(reply, row, key):
    assert reply["hit"], reply["answer_md"]
    parsed = reply["parsed"]
    assert parsed["date_range"]["start"] == parsed["date_range"]["end"] == str(row.biz_date)
    assert parsed["filters"]["store_ids"] == [row.store_id]
    assert parsed["metrics"][0] == key
    label, expected = {
        "revenue": ("营业额", f"¥{row.revenue:,.2f}"),
        "traffic": ("客流", f"{row.traffic:,}"),
        "orders": ("订单量", f"{row.orders:,}"),
        "avg_ticket": ("客单价", f"¥{row.revenue/row.orders:,.1f}"),
    }[key]
    values = {v["metric"]:v["value"] for v in reply["table"]["rows"]}
    assert values[label] == expected
    assert expected in reply["answer_md"]


@pytest.mark.parametrize("query,key", [
    ("昨天营业额多少","revenue"), ("昨天的客流","traffic"), ("昨日订单量","orders"),
    ("昨天本店客单价","avg_ticket"), ("昨儿咱店卖了多少钱","revenue"),
    ("昨天营业鹅多少","revenue"), ("昨天营页额多少","revenue"), ("昨天来了多少人","traffic"),
    ("昨天出了多少单","orders"), ("昨天每单平均多少钱","avg_ticket")])
def test_metric(ask, db, latest_date, query, key):
    verify(ask(query), metric(db, latest_date), key)


@pytest.mark.parametrize("query,words", [
    ("今天营业额","未同步"), ("明天营业额多少","未来"), ("2026年2月30日营业额","日期"),
    ("帮我看看","请"), ("本店利润是多少","利润"), ("昨天赚了多少钱","利润"),
    ("前天鸡腿肉库存","快照"), ("昨天本店人均消费","人均")])
def test_no_substitution(ask, query, words):
    reply = ask(query)
    assert not reply["hit"] and not reply["table"] and not reply["chart"]
    assert words in reply["answer_md"]


@pytest.mark.parametrize("name", [False,True], ids=["id","name"])
def test_other_store(ask, db, name):
    other = db.get(Store,"S0002")
    answer = ask("昨天"+(other.name if name else other.id)+"营业额", code=403)
    assert "¥" not in str(answer)


def test_followup(ask, db, latest_date):
    verify(ask("昨天营业额多少"), metric(db,latest_date), "revenue")
    before = metric(db,latest_date-timedelta(days=1))
    verify(ask("那前天呢"), before, "revenue")
    verify(ask("客流呢？"), before, "traffic")
    verify(ask("那昨天呢"), metric(db,latest_date), "traffic")


def test_switch(ask, db, latest_date):
    ask("前天营业额")
    verify(ask("客流呢？","S0002"), metric(db,latest_date,"S0002"), "traffic")


def test_compare(ask,db,latest_date):
    reply = ask("昨天和前天营业额差多少")
    a,b = metric(db,latest_date-timedelta(days=1)), metric(db,latest_date)
    assert reply["hit"]
    for value in (a.revenue,b.revenue):
        assert f"¥{value:,.2f}" in reply["answer_md"]
    assert f"{b.revenue-a.revenue:+,.2f}" in reply["answer_md"]
    follow = ask("客流呢？")
    assert follow["hit"] and follow["parsed"]["metrics"] == ["traffic"]
    for row in (a, b):
        assert str(row.biz_date) in follow["answer_md"]
        assert f"{row.traffic:,}" in follow["answer_md"]


def test_timeout(client,monkeypatch):
    def timeout(*args,**kwargs):
        raise httpx.ReadTimeout("internal details")
    monkeypatch.setattr(workflows,"execute",timeout)
    r = client.post(LOCAL,json={"query":"昨天营业额"})
    assert r.status_code == 200
    data = r.json()
    assert not data["hit"] and "超时" in data["answer_md"] and "internal" not in data["answer_md"]
    assert data["steps"][-1]["status"] == "failed"


def test_timeout_second_step(client,monkeypatch):
    real = workflows.execute
    def timeout(db,tool,*args,**kwargs):
        if tool == workflows.TOOLS["schedule"]:
            raise TimeoutError()
        return real(db,tool,*args,**kwargs)
    monkeypatch.setattr(workflows,"execute",timeout)
    r = client.post(LOCAL,json={"query":"S0001昨天营业额，明天怎么排班"})
    d = r.json()
    assert d["status"] == "partial" and "超时" in d["answer_md"] and "¥" in d["answer_md"]
    assert not d["hit"] and d["steps"][-1]["status"] == "failed"

@pytest.mark.parametrize("url", [LOCAL, STANDARD])
def test_regional_ranking(client, db, latest_date, url):
    region = db.get(Store, "S0001").region
    sid = uuid4().hex
    def ask_region(q):
        return client.post(url, json=dict(query=q, role="ops", session_id=sid,
                                          scope=dict(type="region", value=region)))

    row, shop = db.execute(select(DailyMetric, Store).join(Store, DailyMetric.store_id == Store.id)
        .where(Store.region == region, DailyMetric.biz_date == latest_date)
        .order_by(DailyMetric.revenue, Store.id)).first()
    clarify = ask_region("昨天哪家店营业额低").json()
    assert not clarify["hit"] and "最低" in clarify["answer_md"] and "降幅" in clarify["answer_md"]
    result = ask_region("最低").json()
    assert result["hit"] and shop.name in result["answer_md"]
    assert f"¥{row.revenue:,.2f}" in result["answer_md"]
    outside = db.scalar(select(Store).where(Store.region != region))
    denied = ask_region(outside.name + "昨天营业额")
    assert denied.status_code == 403 and "¥" not in denied.text
