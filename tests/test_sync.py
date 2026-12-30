"""隔离接入库，模拟超时、半页坏数据、重放、跨天补偿和库存查询。"""
from datetime import date, datetime, time, timedelta
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.integrations.client import SourceClient
from app.integrations.schemas import Sales, Stock, SyncRequest
from app.models import DailyMetric, InventoryItem, Store
from app.services import sync, qa, metrics, scheduling
from app.sync_models import Checkpoint, Hourly, Order, Movement, Task, Version
from mock_services.source import create_source, generate, profiles


@pytest.fixture
def isolated(monkeypatch,tmp_path):
    engine = create_engine("sqlite:///"+(tmp_path/"sync.db").as_posix())
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine,expire_on_commit=False,autoflush=False)
    monkeypatch.setattr(sync,"SessionLocal",sessions)
    monkeypatch.setattr(settings,"sync_enabled",True)
    monkeypatch.setattr(settings,"sync_api_key","test-only")
    monkeypatch.setattr(settings,"seed_stores",3)
    monkeypatch.setattr(settings,"seed_days",8)
    def factory(source):
        client = SourceClient(source)
        client.http.close()
        client.http = TestClient(create_source(source),headers={"X-API-Key":"test-only"})
        return client
    monkeypatch.setattr(sync,"SourceClient",factory)
    with sessions() as session:
        yield session
    engine.dispose()


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_import_replay_and_backfill(isolated):
    db = isolated
    first = sync.run_sync(SyncRequest())
    assert all(t["status"]=="success" and t["inserted_count"]==27 for t in first)
    assert count(db,Store)==3 and count(db,DailyMetric)==27
    assert count(db,Movement)==27*7 and count(db,InventoryItem)==21
    assert count(db,Hourly)>=3*8*12
    assert count(db,Order)==db.scalar(select(func.sum(DailyMetric.orders)))
    assert db.scalar(select(func.sum(Order.cents))) == round(db.scalar(select(func.sum(DailyMetric.revenue)))*100)
    previous = db.get(Checkpoint,"pos").stamp
    replay = sync.run_sync(SyncRequest(sync_type="full"))
    assert all(t["inserted_count"]==0 for t in replay)
    day = date.today()-timedelta(days=10)
    before = db.get(Checkpoint,"pos").stamp
    tasks = sync.run_sync(SyncRequest(sync_type="manual",start_date=day,end_date=day,store_id="S0001"))
    assert all(t["total_count"]==1 and t["inserted_count"]==1 for t in tasks)
    db.expire_all()
    assert db.get(Checkpoint,"pos").stamp==before>=previous
    assert db.scalar(select(func.min(InventoryItem.updated_date)))==date.today()
    assert all(t["status"]=="success" for t in sync.run_sync(SyncRequest()))
    assert count(db,DailyMetric)==28


def test_inventory_scope_and_purchase(isolated):
    sync.run_sync(SyncRequest())
    scope = dict(type="store",value="S0001")
    answer = qa.ask(isolated,query="本店鸡腿肉库存有多少",role="manager",scope=scope)
    assert answer["intent"]=="inventory" and len(answer["table"]["rows"])==1
    assert answer["table"]["rows"][0]["item"]=="鸡腿肉"
    assert "建议采购" in qa.ask(isolated,query="明天本店鸡腿肉采购多少",role="manager",scope=scope)["answer_md"]


def test_bad_batch_does_not_advance_checkpoint(isolated,monkeypatch):
    original = SourceClient.pages
    def corrupt(self,resource,**params):
        for page in original(self,resource,**params):
            if resource=="sales/daily":
                page[0]["gross"]=-1
            yield page
    with monkeypatch.context() as m:
        m.setattr(SourceClient,"pages",corrupt)
        task = sync.run_sync(SyncRequest(source="pos"))[0]
    assert task["failed_count"]==1 and task["status"]=="partial"
    assert isolated.get(Checkpoint,"pos") is None
    assert count(isolated,DailyMetric)==26
    retry = sync.run_sync(SyncRequest(source="pos"))[0]
    assert retry["inserted_count"]==1 and retry["status"]=="success"
    assert count(isolated,DailyMetric)==27


def test_current_day_matching_and_stale_updates(isolated):
    db = isolated
    sync.run_sync(SyncRequest(sync_type="full"))
    day = date.today()
    shop = profiles(settings.seed_random_seed,3)[0]
    sid = shop["id"]
    # 重放同一天中午和傍晚的两个快照。
    version = db.get(Version,("pos",day,sid))
    version.stamp = datetime.combine(day,time.min)
    task = db.get(Task,1)
    for hour in [12,18,12]:
        stamp = datetime.combine(day,time(hour))
        data = generate(shop,day,stamp,"pos")
        sync.apply_page(db,task,[data],{sid},stamp)
        db.commit()
        baseline,_ = metrics.get_baseline_same_weekday(db,day,store_ids=[sid])
        if hour==12 and version.stamp==stamp:
            noon = baseline[sid]["revenue"]
    assert version.stamp.hour==18
    assert baseline[sid]["revenue"]>noon>0
    assert db.scalar(select(func.count()).select_from(Hourly).filter_by(biz_date=day,store_id=sid))==8


def test_no_writes_to_seeded_data(isolated):
    sync.run_sync(SyncRequest())
    isolated.scalar(select(DailyMetric)).source="POS/库存"
    isolated.commit()
    assert sync.run_sync(SyncRequest(source="pos"))[0]["status"]=="failed"


@pytest.mark.parametrize("source",["pos","inventory"])
def test_source_auth_paging(isolated,source):
    app = TestClient(create_source(source))
    path = "/api/v1/"+("sales/daily" if source=="pos" else "inventory")
    assert app.get(path).status_code==401
    result = app.get(path,params={"size":2},headers={"X-API-Key":"test-only"}).json()
    assert result["more"] and len(result["data"])==2
    next_page = app.get(path,params={"size":2,"page":2,"snapshot":result["snapshot"]},headers={"X-API-Key":"test-only"}).json()
    assert not next_page["more"] and len(next_page["data"])==1


@pytest.mark.parametrize("status,attempts",[(401,1),(503,4),(429,4)])
def test_retry_policy(monkeypatch,status,attempts):
    calls = Mock(return_value=httpx.Response(status))
    monkeypatch.setattr("app.integrations.client.time.sleep",lambda _:None)
    client = SourceClient("pos",httpx.MockTransport(calls))
    with pytest.raises(httpx.HTTPStatusError):
        client.get("/health")
    assert calls.call_count==attempts
    client.http.close()


def test_timeout_then_success(monkeypatch):
    calls = Mock(side_effect=[httpx.ReadTimeout("timeout"),httpx.Response(200,json={"ok":True})])
    monkeypatch.setattr("app.integrations.client.time.sleep",lambda _:None)
    client = SourceClient("pos",httpx.MockTransport(calls))
    assert client.get("/health")["ok"] and calls.call_count==2
    client.http.close()


def test_invalid_amount_and_unit():
    p = profiles(42,1)[0]
    sale = generate(p,date.today(),datetime.now(),"pos")
    sale["gross"]+=1
    with pytest.raises(ValueError):
        Sales.model_validate(sale)
    stock = generate(p,date.today(),datetime.now(),"inventory")
    stock["items"][0]["unit"]="oz"
    with pytest.raises(ValueError):
        Stock.model_validate(stock)


def test_sync_api_guards(client):
    assert client.get("/api/sync/status").json()["enabled"] is False
    assert client.post("/api/sync/run",json={}).status_code==409
    assert client.post("/api/sync/run",json={"sync_type":"manual"}).status_code==422
    assert client.get("/api/sync/tasks/9999999").status_code==404


def test_stock_rollover(isolated):
    sync.run_sync(SyncRequest())
    previous = {}
    for row in isolated.scalars(select(Movement).order_by(Movement.biz_date)):
        key = row.store_id,row.ingredient
        if key in previous:
            assert row.opening == previous[key]
        assert row.closing == pytest.approx(row.opening+row.inbound-row.outbound-row.waste)
        previous[key] = row.closing


def test_partial_hour_matches_elapsed_time(isolated):
    sync.run_sync(SyncRequest())
    day = date.today()
    sid = "S0001"
    metric = isolated.scalar(select(DailyMetric).filter_by(store_id=sid,biz_date=day))
    metric.updated_at = datetime.combine(day,time(12,30))
    isolated.flush()
    baseline,_ = metrics.get_baseline_same_weekday(isolated,day,store_ids=[sid])
    prior = isolated.scalars(select(Hourly).filter_by(store_id=sid,biz_date=day-timedelta(days=7))).all()
    expected = sum(h.cents*(1 if h.hour<12 else .5 if h.hour==12 else 0) for h in prior)/100
    assert abs(baseline[sid]["revenue"]-expected)<.01


def test_schedule_uses_observed_hourly_traffic(isolated):
    sync.run_sync(SyncRequest())
    target = date.today()+timedelta(days=1)
    sid = "S0001"
    for row in isolated.scalars(select(Hourly).filter_by(store_id=sid,biz_date=target-timedelta(days=7))):
        row.traffic = 100 if row.hour==13 else 0
    isolated.flush()
    result = scheduling.generate_advice(isolated,sid,target,use_llm=False,persist=False)
    assert sum(h["traffic"] for h in result["hourly"] if h["hour"]!=13)==0
    assert result["forecast_traffic"]>0

def test_live_scope_amounts_stock_and_permissions(isolated):
    from fastapi import HTTPException
    from app.api.overview import live
    from app.schemas import Scope
    sync.run_sync(SyncRequest())
    ids = list(isolated.scalars(select(Store.id)))
    isolated.info["scope"] = Scope(type="store", value=ids[0])
    one = live(detail=True, db=isolated)
    assert one["stores"] == 1 and one["stock"] == 7
    assert {i["id"] for i in one["items"] + one["sales"]} == {ids[0]}
    assert round(sum(h["revenue"] for h in one["hours"]), 2) == one["revenue"]
    assert one["orders"] == sum(h["orders"] for h in one["hours"])
    assert metrics.fmt_money_exact(one["revenue"]) == f'¥{one["revenue"]:,.2f}'
    assert metrics.fmt_money_exact(77.12) == "¥77.12"
    with pytest.raises(HTTPException) as err:
        live(store_id=ids[1], detail=True, db=isolated)
    assert err.value.status_code == 403
    isolated.info.clear()
    all_stores = live(detail=True, db=isolated)
    assert len(all_stores["sales"]) == 3 and all_stores["stock"] == 21
    assert all_stores["low_stores"] == len({r["id"] for r in all_stores["items"] if r["risk"] == "low"})
    assert all_stores["over_stores"] == len({r["id"] for r in all_stores["items"] if r["risk"] == "over"})
    isolated.query(Version).filter_by(source="inventory", store_id=ids[0]).delete()
    isolated.commit()
    assert live(db=isolated)["timing"]["sources"]["inventory"]["stale"]


def test_source_plan_gate_and_next_tick(isolated, monkeypatch):
    from fastapi import HTTPException
    from app.api.sync import PlanInput, update_plan
    from app.services.sync_plan import next_tick, plans
    from app.services.scheduler import SchedulerService
    from pydantic import ValidationError
    plan = PlanInput(source="inventory", active=False, minutes=10)
    monkeypatch.setattr(SchedulerService,"running",property(lambda _: False))
    with pytest.raises(HTTPException) as err:
        update_plan(plan, isolated)
    assert err.value.status_code == 409
    monkeypatch.setattr(SchedulerService,"running",property(lambda _: True))
    update_plan(plan, isolated)
    isolated.expire_all()
    assert plans(isolated)["inventory"] == {"active":False,"minutes":10}
    assert plans(isolated)["pos"]["active"]
    for invalid in (0, 1441):
        with pytest.raises(ValidationError):
            PlanInput(source="pos", active=True, minutes=invalid)
    assert next_tick(datetime(2026,1,1,23,59),7) == datetime(2026,1,2)
    assert next_tick(datetime(2026,1,1,10,5),5) == datetime(2026,1,1,10,10)
