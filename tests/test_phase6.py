"""用面试原话做对话回归，独立按门店日记录核对排名。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import DailyMetric, Store
from app.services.metrics import get_baseline_same_weekday


@pytest.fixture(params=["/api/workflows/run", "/api/qa/ask"])
def ask(client, request):
    sid = uuid4().hex

    def turn(q, *, store=False, code=200):
        scope = dict(type="store", value="S0001") if store else dict(type="region", value="华东")
        r = client.post(request.param, json=dict(session_id=sid, query=q, scope=scope,
                                                role="manager" if store else "ops"))
        assert r.status_code == code, r.text
        return r.json()
    return turn


def revenues(db, start, end):
    rows = db.execute(select(Store.id, DailyMetric.revenue)
                      .join(DailyMetric, DailyMetric.store_id == Store.id)
                      .where(Store.region == "华东", DailyMetric.biz_date.between(start, end)))
    totals = {}
    for sid, value in rows:
        totals[sid] = totals.get(sid, 0) + float(value)
    return totals


@pytest.mark.parametrize("choice", ["最低", "降幅最大"])
def test_low(ask, db, latest_date, choice):
    first = ask("昨天华东区哪家店营业额低？")
    assert first["status"] == "clarify" and not first["table"]
    assert choice in [s["query"] for s in first["suggestions"]]
    result = ask(choice)
    values = revenues(db, latest_date, latest_date)
    if choice == "降幅最大":
        baseline, _ = get_baseline_same_weekday(db, latest_date)
        values = {k:v/baseline[k]["revenue"] for k,v in values.items()}
    assert result["parsed"]["selected_store"] == min(values, key=values.get)
    assert result["parsed"]["date_range"]["end"] == str(latest_date)


@pytest.mark.parametrize("query", ["昨天哪家店跌得最多", "昨天华东区哪家店营业额下降最多，为什么？"])
def test_rank_follow(ask, db, query):
    first = ask(query)
    assert first["parsed"]["rank_by"] == "change" and first["parsed"]["sort"] == "asc"
    assert first["parsed"]["selected_store"]
    prompt = ask("那上周呢？")
    assert prompt["status"] == "clarify" and "上上周" in prompt["answer_md"]
    result = ask("确认")
    parsed = result["parsed"]
    assert parsed["tasks"] == ["rank"] and not parsed["filters"]["store_ids"]
    assert parsed["filters"]["regions"] == ["华东"]
    start, end = (date.fromisoformat(parsed["date_range"][key]) for key in ("start", "end"))
    assert start.weekday() == 0 and (end - start).days == 6
    current = revenues(db, start, end)
    before = revenues(db, start - timedelta(days=7), start - timedelta(days=1))
    ratios = {k:v/before[k] for k,v in current.items()}
    if min(ratios.values()) < 1:
        assert parsed["selected_store"] == min(ratios, key=ratios.get)
        assert "上一周期" in result["answer_md"]
    else:
        assert not result["hit"]


def test_explicit_store(ask):
    first = ask("昨天哪家店跌得最多")
    result = ask("这家店上周营业额趋势")
    assert result["parsed"]["selected_store"] == first["parsed"]["selected_store"]
    assert result["parsed"]["tasks"] == ["trend"]


@pytest.mark.parametrize("q,days", [("看一下昨天的营业额，再帮我排一下明天的班", 1),
                                   ("昨天营业额多少，明天怎么排班", 1),
                                   ("昨天的营业额，再给出后天排班建议", 2)])
def test_two_dates(ask, q, days):
    result = ask(q, store=True)
    assert result["status"] == "success" and result["parsed"]["tasks"] == ["query", "schedule"]
    steps = {s["step"]: s for s in result["steps"]}
    assert steps["query"]["date"] == str(date.today() - timedelta(days=1))
    assert steps["schedule"]["target_date"] == str(date.today() + timedelta(days=days))
    assert all(steps[t]["store_id"] == "S0001" for t in ("query", "schedule"))


def test_partial(ask):
    result = ask("看一下昨天的营业额，再帮我排一下明天的班")
    assert result["status"] == "partial" and "请先指定门店" in result["answer_md"]
    assert "营业额 **" in result["answer_md"]
    ask("S0002", code=403)
    resumed = ask("S0001")
    assert resumed["hit"] and resumed["parsed"]["tasks"] == ["schedule"]
    assert resumed["parsed"]["target_date"] == result["parsed"]["target_date"]


def test_history_and_scope(ask):
    result = ask("昨天排了几个人", store=True)
    assert not result["hit"] and "考勤" in result["answer_md"]
    ask("昨天S0002营业额多少", store=True, code=403)
    assert ask("明天排几个人合适", store=True)["hit"]
    assert "仅可查询本店" in ask("帮我查隔壁店的营业额", store=True, code=403)["detail"]
    assert ask("帮我查隔壁店的营业额")["status"] == "clarify"


def test_cancel(ask):
    ask("昨天哪家店跌得最多")
    ask("那上周呢")
    result = ask("取消")
    assert "已取消" in result["answer_md"] and not result["hit"]
