"""看板时间应对应可见门店及数据来源，刷新页面不能推进更新时间。"""
from datetime import datetime, time

from sqlalchemy import select

from app.config import settings
from app.models import Store
from app.services.live import snapshot
from app.sync_models import Version


def test_seed_and_legacy_inventory_time(db, any_store):
    store = any_store["id"]
    data = snapshot(db, None, store, detail=True)
    sale = data["sales"][0]["updated_at"]
    stock = data["items"][0]["updated_at"]
    assert sale and stock
    assert data["timing"]["sources"]["inventory"]["newest"] == stock
    assert data["timing"]["sources"]["pos"]["newest"] == sale
    version = db.get(Version, ("seed_inventory", data["items"][0]["day"], store))
    db.delete(version)
    db.flush()
    old = snapshot(db, None, store, detail=True)
    assert old["items"][0]["updated_at"] is None
    assert old["timing"]["sources"]["inventory"]["newest"] is None
    assert old["timing"]["sources"]["pos"]["newest"] == sale
    db.rollback()


def test_region_times_by_source(db, monkeypatch, any_store, latest_date):
    monkeypatch.setattr(settings, "sync_enabled", True)
    region = any_store["region"]
    a, b = db.scalars(select(Store.id).where(Store.region == region).limit(2))
    other = db.scalar(select(Store.id).where(Store.region != region))
    def stamp(minute):
        return datetime.combine(latest_date, time(12,minute))
    for source, store, minute in [("pos",a,25),("pos",b,20),("inventory",a,15),("inventory",b,0),
                                  ("inventory",other,59)]:
        db.add(Version(source=source,store_id=store,biz_date=latest_date,stamp=stamp(minute)))
    db.flush()
    result = snapshot(db, region, None, detail=True)
    clocks = result["timing"]["sources"]
    assert (clocks["pos"]["oldest"],clocks["pos"]["newest"]) == (stamp(20),stamp(25))
    assert (clocks["inventory"]["oldest"],clocks["inventory"]["newest"]) == (stamp(0),stamp(15))
    assert all(r["updated_at"] == stamp(15) for r in result["items"] if r["id"] == a)
    single = snapshot(db,None,b)["timing"]["sources"]
    assert single["inventory"]["newest"] == stamp(0)
    assert single["pos"]["newest"] == stamp(20)
    db.rollback()
