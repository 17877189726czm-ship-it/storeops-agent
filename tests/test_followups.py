from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.diagnosis import followup_list, followup_save
from app.database import Base
from app.models import DailyMetric, DiagnosisRecord, InventoryItem, Store, StoreFollowup
from app.schemas import Scope
from app.services.diagnosis import set_adoption
from app.services.followups import Action, outcome
from app.services.live import snapshot


@pytest.fixture
def local():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        today = date.today()
        for sid in ("A", "B"):
            db.add(Store(id=sid, name=sid, region=sid, city="城", store_format="街边店",
                         seats=20, table_count=5, staff_quota=5, opened_year=2020, manager_name="测试"))
            db.add(DailyMetric(store_id=sid, biz_date=today, revenue=1200, orders=20, traffic=35))
            db.add(DiagnosisRecord(run_id="demo", store_id=sid, biz_date=today, rule_code="test",
                rule_name="客流下滑", cause_category="客流", severity="高", main_cause="待核对",
                evidence_json="{}", status="待处理"))
            db.add(InventoryItem(store_id=sid, ingredient="鱼", category="生鲜", unit="kg", stock_qty=1,
                avg_daily_usage=5, usage_per_order=.1, shelf_life_days=2, unit_cost=10, updated_date=today))
        db.commit()
        db.info["scope"] = Scope(type="store", value="A")
        db.info["account"] = SimpleNamespace(username="测试店长")
        yield db
    engine.dispose()


def action(store="A", kind="diagnosis", subject="test"):
    return Action(store_id=store, day=date.today(), subject=subject, kind=kind, action="核对客流")


def test_adoption_is_not_execution(local):
    rec = local.scalar(select(DiagnosisRecord).filter_by(store_id="A"))
    set_adoption(local, rec.id, True)
    assert followup_list(db=local, done=True)["total"] == 0
    assert followup_list(db=local)["total"] == 2
    followup_save(action(), local)
    assert rec.status == "已执行"
    assert followup_list(db=local)["total"] == 1
    row = followup_list(db=local, done=True)["items"][0]
    assert row["actor"] == "测试店长" and "等待" in row["outcome"]
    for call in [lambda: followup_save(action(), local), lambda: set_adoption(local, rec.id, False)]:
        with pytest.raises(HTTPException) as err:
            call()
        assert err.value.status_code == 409
    local.delete(rec)
    local.commit()
    assert followup_list(db=local, done=True)["total"] == 1


@pytest.mark.parametrize("scope", ["region", "store"])
def test_boundary(local, scope):
    local.info["scope"] = Scope(type=scope, value="A")
    assert {r["store_id"] for r in followup_list(db=local)["items"]} == {"A"}
    for call in [lambda: followup_save(action("B"), local), lambda: followup_list(store_id="B", db=local)]:
        with pytest.raises(HTTPException) as err:
            call()
        assert err.value.status_code == 403


def test_stock_history_and_repeat(local):
    payload = action(kind="low", subject="鱼")
    followup_save(payload, local)
    with pytest.raises(HTTPException) as err:
        followup_save(payload, local)
    assert err.value.status_code == 409
    assert not any(t["kind"] == "low" for t in snapshot(local,None,"A")["priorities"])
    row = local.scalar(select(StoreFollowup))
    assert "等待" in followup_list(db=local, done=True)["items"][0]["outcome"]
    row.created_at = datetime.now()-timedelta(days=2)
    local.scalar(select(InventoryItem).filter_by(store_id="A")).stock_qty = 6
    local.commit()
    assert "0.20 → 1.20" in followup_list(db=local, done=True)["items"][0]["outcome"]


def test_match_weekday_and_missing_values():
    day = date.today()-timedelta(days=4)
    row = SimpleNamespace(created_at=datetime.combine(day, datetime.min.time()), store_id="A", kind="diagnosis")
    assert "缺少" in outcome(row, {}, {})
    metrics = {("A",day+timedelta(days=n)):SimpleNamespace(revenue=v, traffic=v, orders=0, waste_cost=10)
               for n,v in [(-6, 100), (1, 120)]}
    text = outcome(row, metrics, {})
    assert "+20.00元" in text and "+20 人" in text and "暂不可比" in text and "-1.67" in text


def test_blank_rejected(client):
    data = action().model_dump(mode="json")
    data["action"] = "  "
    assert client.post("/api/diagnosis/followups",json=data).status_code == 422
