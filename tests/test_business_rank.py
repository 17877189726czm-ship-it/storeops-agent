"""与完整门店计算对照，检查候选裁剪不改变表格、图表和诊断依据。"""
import pytest
from sqlalchemy import select

from app.models import DailyMetric, Store
from app.services import qa
from app.services.nlu import parse_with_rules


@pytest.mark.parametrize("metric", ["revenue", "orders", "traffic"])
@pytest.mark.parametrize("order", ["asc", "desc"])
def test_ranking_equivalent(db, latest_date, monkeypatch, metric, order):
    stores = list(db.scalars(select(Store).order_by(Store.id)))
    parsed, _ = parse_with_rules("昨天营业额最低的3家门店", latest_date)
    parsed.update(metrics=[metric], sort=order, rank_by="value", limit=3)
    result = qa._exec_rank(db, stores, parsed, latest_date)
    monkeypatch.setattr(qa, "_rank_candidates", lambda db, stores, *args: stores)
    assert result == qa._exec_rank(db, stores, parsed, latest_date)


def test_ties_and_change_require_full_set(db, latest_date):
    stores = list(db.scalars(select(Store).order_by(Store.id)))
    parsed = dict(metrics=["revenue"], sort="asc", rank_by="value", limit=1)
    assert len(qa._rank_candidates(db, stores, latest_date, parsed)) == 2
    for override in [dict(rank_by="change"), dict(condition={"metric":"traffic"})]:
        assert qa._rank_candidates(db, stores, latest_date, parsed | override) is stores
    for row in db.scalars(select(DailyMetric).where(DailyMetric.biz_date == latest_date).limit(2)):
        row.revenue = 0
    db.flush()
    assert qa._rank_candidates(db, stores, latest_date, parsed) is stores
    result = qa._exec_rank(db, stores, dict(parsed, date_range=dict(
        start=str(latest_date), end=str(latest_date), label="昨天"),
        filters=dict(regions=[], cities=[], formats=[], store_ids=[])), latest_date)
    assert not result["facts"]["unique_first"]


@pytest.mark.parametrize("op,symbol", [("<", "<"), ("<=", "≤"), (">", ">"), (">=", "≥")])
def test_empty_rank_shows_exact_filter(db, latest_date, op, symbol):
    stores = list(db.scalars(select(Store).order_by(Store.id)))
    parsed, _ = parse_with_rules("昨天营业额最高的门店", latest_date)
    threshold = -1 if op.startswith("<") else 999999
    parsed["condition"] = dict(metric="revenue", op=op, value=threshold)
    result = qa._exec_rank(db, stores, parsed, latest_date)
    assert not result["hit"]
    assert f"营业额 {symbol} {threshold:g}" in result["answer_md"]
