"""指标口径层测试：派生指标、变化率、同星期基线。"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.models import DailyMetric
from app.services.metrics import (
    compute_changes,
    derive_metrics,
    get_baseline_same_weekday,
    get_latest_date,
    get_metrics_for_date,
    get_prev_period,
    pct_change,
)


def test_derive_metrics_formula():
    m = derive_metrics(revenue=10000, orders=100, traffic=200, waste_cost=300, table_count=20)
    assert m["avg_ticket"] == 100.0
    assert m["table_turnover"] == 5.0
    assert m["conversion_rate"] == 50.0
    assert m["waste_rate"] == 3.0


def test_derive_metrics_zero_guard():
    m = derive_metrics(revenue=0, orders=0, traffic=0, waste_cost=0, table_count=0)
    assert m["avg_ticket"] == 0.0
    assert m["table_turnover"] == 0.0
    assert m["conversion_rate"] == 0.0
    assert m["waste_rate"] == 0.0


def test_pct_change():
    assert pct_change(110, 100) == 10.0
    assert pct_change(90, 100) == -10.0
    assert pct_change(None, 100) is None
    assert pct_change(100, 0) is None
    assert pct_change(100, None) is None


def test_compute_changes_contains_all_metrics():
    target = derive_metrics(revenue=9000, orders=90, traffic=200, waste_cost=450, table_count=20)
    baseline = derive_metrics(revenue=10000, orders=100, traffic=200, waste_cost=300, table_count=20)
    chg = compute_changes(target, baseline)
    assert chg["revenue_chg"] == -10.0
    assert chg["orders_chg"] == -10.0
    assert chg["traffic_chg"] == 0.0
    assert chg["avg_ticket_chg"] == 0.0
    assert chg["conversion_chg"] == -10.0
    assert abs(chg["waste_rate_diff"] - 2.0) < 1e-9
    assert compute_changes(target, None)["revenue_chg"] is None


def test_baseline_uses_previous_four_same_weekdays(db, latest_date):
    baseline, used = get_baseline_same_weekday(db, latest_date)
    expected = [latest_date - timedelta(weeks=i) for i in range(1, 5)]
    assert sorted(used) == sorted(expected)
    assert len(baseline) > 0

    # 手工核对第一家门店的基线营业额均值
    store_id = next(iter(baseline))
    rows = db.scalars(
        select(DailyMetric).where(DailyMetric.store_id == store_id, DailyMetric.biz_date.in_(expected))
    ).all()
    manual = sum(r.revenue for r in rows) / len(rows)
    assert abs(baseline[store_id]["revenue"] - manual) < 1e-6


def test_latest_date_and_daily_rows(db, latest_date):
    rows = get_metrics_for_date(db, latest_date)
    assert len(rows) == 24
    first = next(iter(rows.values()))
    assert first.revenue > 0 and first.orders > 0
    assert get_latest_date(db) == latest_date


def test_prev_period_is_adjacent_equal_length():
    end = date(2026, 12, 14)
    start = end - timedelta(days=6)
    prev_start, prev_end = get_prev_period(start, end)
    assert (prev_end - prev_start).days == (end - start).days
    assert prev_end == start - timedelta(days=1)


def test_threshold_boundaries():
    from app.services.metrics import matches_threshold

    for op in ("<", "<=", ">", ">="):
        assert matches_threshold(0, op, 0) == ("=" in op)
        assert not matches_threshold(None, op, 0)
    for value in (-1, 0, 1):
        assert matches_threshold(value, "between", [-1, 1])
    assert not matches_threshold(2, "between", [-1, 1])
