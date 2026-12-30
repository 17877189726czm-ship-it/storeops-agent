"""首页主动提醒的排序、权限范围和降级测试。"""
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import DiagnosisRecord
from app.services.live import priorities


DAY = date(2026, 12, 28)


@pytest.fixture
def sources():
    return {key: dict(day=DAY, covered=1, stale=False) for key in ("pos", "inventory")}


def food(name, days, shelf=2):
    risk = "unknown" if days is None else "low" if days < .8 else "over" if days > shelf else "ok"
    return dict(day=DAY, id="A", store="甲店", risk=risk, days=days, name=name, shelf_life=shelf)


def test_stock_priority(sources):
    rows = [food("鱼", 6, 5), food("肉", 4), food("菜", .3), food("蛋", .1)]
    def first(items):
        return priorities(None, sources, {"A":"甲店"}, [], items)[0]
    assert first(rows)["ingredient"] == "蛋"
    assert first(rows[:2])["ingredient"] == "肉"
    assert first([food("菜", None)])["kind"] == "unknown"
    assert priorities(None, sources, {"A":"甲店"}, [], [food("菜", 1)]) == []
    assert priorities(None, sources, {}, [], []) == []


@pytest.mark.parametrize("failure", [{"covered":0}, {"status":"partial"}, {"status":"failed"},
                                     {"stale":True}, {"day":None}])
def test_incomplete_source(sources, failure):
    for src in sources.values():
        src.update(failure)
    tasks = priorities(None, sources, {"A":"甲店"}, ["A"], [food("鱼", .1)])
    assert [t["kind"] for t in tasks] == ["check_stock", "check_sales"]


def test_mixed_inventory_days(sources):
    older = food("肉", .1)
    older["day"] -= timedelta(days=1)
    assert priorities(None, sources, {"A":"甲店"}, [], [older, food("鱼", 4)])[0]["kind"] == "check_stock"


def test_only_pending_for_selected_store_day(sources):
    engine = create_engine("sqlite://")
    DiagnosisRecord.__table__.create(engine)
    with Session(engine) as db:
        def record(store="A", severity="高", status="待处理", day=DAY):
            return DiagnosisRecord(run_id="test", store_id=store, biz_date=day, rule_code="test",
                rule_name="客流下滑", cause_category="客流", severity=severity, status=status,
                main_cause="客流", evidence_json="{}")
        high = record()
        db.add_all([record("B"), record(status="已忽略"), record(day=DAY-timedelta(days=1)),
                    record(severity="中"), high])
        db.flush()
        def tasks(days):
            return priorities(db, sources, {"A":"甲店"}, ["A"], [food("肉", days)])
        assert tasks(4)[0]["record_id"] == high.id
        assert tasks(.1)[0]["kind"] == "low"
        high.status = "已采纳"
        assert tasks(4)[0]["kind"] == "over"
        assert tasks(4)[1]["severity"] == "中"
        sources["pos"]["stale"] = True
        assert [t["kind"] for t in tasks(.2)] == ["check_sales", "low"]
    engine.dispose()
