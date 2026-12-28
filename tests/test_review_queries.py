"""复盘汇总与门店榜单必须使用同一次经营数据读取。"""
from datetime import timedelta

import pytest
from sqlalchemy import event, select

from app.models import DailyMetric, Store
from app.services.review import generate_review


@pytest.mark.parametrize("period", ["daily", "weekly"])
@pytest.mark.parametrize("scope", ["store", "region", "group"])
def test_review_reads(db, latest_date, any_store, period, scope):
    # 避开当日实时快照分支，该分支需要额外读取小时数据。
    end = latest_date - timedelta(days=1)
    start = end - timedelta(days=6 if period == "weekly" else 0)
    value = {"store": any_store["id"], "region": any_store["region"], "group": ""}[scope]
    queries = []
    conn = db.connection()

    def capture(conn, cursor, statement, *args):
        queries.append(statement)

    event.listen(conn, "before_cursor_execute", capture)
    try:
        stats = generate_review(db, scope_type=scope, scope_value=value, period_type=period,
                                end_date=end, persist=False, use_llm=False)["stats"]
    finally:
        event.remove(conn, "before_cursor_execute", capture)
    assert len(queries) <= 6, queries
    stores = select(Store.id)
    if scope == "region":
        stores = stores.where(Store.region == value)
    elif scope == "store":
        stores = stores.where(Store.id == value)
    ids = set(db.scalars(stores))
    stmt = select(DailyMetric).where(DailyMetric.store_id.in_(ids))
    rows = list(db.scalars(stmt.where(DailyMetric.biz_date.between(start, end))))
    assert stats["store_count"] == len(ids)
    assert stats["target"]["revenue"] == round(sum(float(r.revenue) for r in rows), 2)
    assert stats["target"]["orders"] == sum(r.orders for r in rows)
    if period == "daily":
        dates = [end - timedelta(weeks=i) for i in range(1, 5)]
    else:
        dates = [start - timedelta(days=i) for i in range(1, 8)]
    prev = list(db.scalars(stmt.where(DailyMetric.biz_date.in_(dates))))
    for item in stats["losers"] + stats["winners"]:
        sid = item["store_id"]
        assert sid in ids
        revenue = sum(float(r.revenue) for r in rows if r.store_id == sid)
        baseline = sum(float(r.revenue) for r in prev if r.store_id == sid)
        if period == "daily":
            baseline /= 4
        assert item["revenue_chg"] == round((revenue-baseline) / baseline * 100, 2)
