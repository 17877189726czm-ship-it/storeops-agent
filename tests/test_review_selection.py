from datetime import timedelta

from sqlalchemy import delete, select

from app.models import DailyMetric, Store
from app.schemas import Scope
from app.services.review import generate_review, list_reports


def test_late_store_uses_own_latest_day_and_region_coverage(db, latest_date, any_store):
    sid, region = any_store["id"], any_store["region"]
    stores = list(db.scalars(select(Store.id).where(Store.region == region)))
    try:
        db.execute(delete(DailyMetric).where(DailyMetric.store_id == sid, DailyMetric.biz_date == latest_date))
        daily = generate_review(db, scope_type="store", scope_value=sid, persist=False, use_llm=False)
        assert daily["stats"]["end"] == (latest_date - timedelta(days=1)).isoformat()
        regional = generate_review(db, scope_type="region", scope_value=region, persist=False, use_llm=False)
        assert regional["stats"]["end"] == latest_date.isoformat()
        assert regional["stats"]["store_count"] == len(stores)-1
        assert regional["stats"]["scope_count"] == len(stores)
        assert "部分上报" in regional["content_md"]
    finally:
        db.rollback()


def test_filter_before_limit_and_preserve_account_boundary(db, client, any_store):
    sid = any_store["id"]
    daily = generate_review(db, scope_type="store", scope_value=sid, use_llm=False)
    generate_review(db, scope_type="store", scope_value=sid, period_type="weekly", use_llm=False)
    generate_review(db, scope_type="group", use_llm=False)
    result = client.get("/api/review/reports", params=dict(limit=1, scope_type="store",
                        scope_value=sid, period_type="daily"))
    assert [row["id"] for row in result.json()["items"]] == [daily["id"]]
    db.info["scope"] = Scope(type="store", value=sid)
    assert list_reports(db, scope_type="group") == []
    assert list_reports(db, scope_value="another") == []
    assert list_reports(db, period_type="daily")[0]["id"] == daily["id"]
