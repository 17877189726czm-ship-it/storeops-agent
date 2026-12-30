"""Quality regressions on synthetic data. Each mutation stays inside the test transaction."""
from copy import deepcopy
from unittest.mock import Mock
from uuid import uuid4
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from app.integrations.schemas import Sales
from app.models import DailyMetric, InventoryItem, Store
from app.services import diagnosis, qa, scheduling, sync
from app.services.nlu import parse_with_rules
from app.sync_models import Hourly, Order, Task, Version
from mock_services.source import generate, profiles


def metric(db, day, shop="S0001"):
    return db.scalar(select(DailyMetric).filter_by(biz_date=day,store_id=shop))


def test_missing_shop_excluded_from_neither_rank_nor_summary(db, latest_date):
    shops=list(db.scalars(select(Store).order_by(Store.id)))
    db.delete(metric(db,latest_date,shops[-1].id))
    db.flush()
    p,_=parse_with_rules("昨天营业额最低的门店",latest_date)
    p.update(rank_by="value",limit=1)
    assert "缺失" in qa._exec_rank(db,shops,p,latest_date)["answer_md"]
    assert not qa._exec_summary(db,shops,p,latest_date)["hit"]


def test_short_baseline(db,latest_date):
    shop=db.get(Store,"S0001")
    db.delete(metric(db,latest_date-timedelta(days=14)))
    db.flush()
    p,_=parse_with_rules("昨天营业额降幅最大",latest_date)
    p["rank_by"]="change"
    assert "缺少" in qa._exec_rank(db,[shop],p,latest_date)["answer_md"]
    assert not qa._ranked_diagnosis(db,[shop],p,latest_date)["hit"]
    assert not diagnosis.explain_store(db,shop,latest_date)["matched"]
    assert not qa._exec_diagnose(db,[shop],p,latest_date)["hit"]
    summary=qa._exec_summary(db,[shop],p,latest_date)
    assert summary["hit"] and "暂不比较" in summary["answer_md"]


@pytest.mark.parametrize("scenario",["closed","zero"])
def test_no_false_cause(db,latest_date,scenario):
    shop=db.get(Store,"S0001")
    if scenario=="closed":
        shop.status="暂停营业"
    else:
        m=metric(db,latest_date)
        m.traffic=m.orders=m.revenue=0
    db.flush()
    p,_=parse_with_rules("昨天营业额最低的店",latest_date)
    assert not qa._exec_rank(db,[shop],p,latest_date)["hit"]
    r=qa._exec_diagnose(db,[shop],p,latest_date)
    assert not r["hit"] and ("停业" if scenario=="closed" else "均为零") in r["answer_md"]


def test_stale_inventory(db,latest_date):
    shop=db.get(Store,"S0001")
    item=db.scalar(select(InventoryItem).filter_by(store_id=shop.id))
    item.updated_date=latest_date-timedelta(days=2)
    db.flush()
    assert "同步" in qa._exec_stock(db,[shop],"库存",{},False)["answer_md"]
    with pytest.raises(ValueError,match="库存快照"):
        scheduling.compute_advice(db,shop,latest_date+timedelta(days=1),use_llm=False)


def batch(db):
    day=date.today()-timedelta(days=90)
    task=Task(source="pos",start_date=day,end_date=day,sync_type="manual")
    db.add(task)
    db.flush()
    sale=generate(profiles(42,10)[0],day,datetime.combine(day,time(23,59)),"pos")
    return task,day,sale


def test_hour_cannot_collect_without_orders(db):
    _,_,sale=batch(db)
    sale["hours"].append({"hour":1,"orders":0,"traffic":0,"cents":1})
    sale["hours"][0]["cents"]-=1
    with pytest.raises(ValueError,match="没有订单"):
        Sales.model_validate(sale)


def test_conflicting_page(db):
    task,day,sale=batch(db)
    sync.apply_page(db,task,[sale,dict(sale,staff=sale["staff"]+1),sale],{"S0001"},datetime.now())
    db.flush()
    assert task.failed_count==1 and metric(db,day) is None


@pytest.mark.parametrize("manual",[True,False])
def test_revised_day(db,manual):
    task,day,sale=batch(db)
    sync.apply_page(db,task,[sale],{"S0001"},datetime.now())
    db.flush()
    before=metric(db,day).revenue
    revised=deepcopy(sale)
    revised["updated_at"]=datetime.combine(day+timedelta(days=1),time(12)).isoformat()
    revised["refund"]+=100
    revised["order_cents"][0]-=100
    revised["hours"][0]["cents"]-=100
    if not manual:
        task.sync_type="incremental"
    for row in (revised,revised,sale):
        sync.apply_page(db,task,[row],{"S0001"},datetime.now())
        db.flush()
    assert task.updated_count==int(manual)
    assert task.failed_count==(0 if manual else 2)
    expected=round(before*100)-(100 if manual else 0)
    assert round(metric(db,day).revenue*100)==expected
    for model in [Order,Hourly]:
        assert db.scalar(select(func.sum(model.cents)).filter_by(store_id="S0001",biz_date=day))==expected
    assert db.get(Version,("pos",day,"S0001")).stamp.date()==day+timedelta(days=int(manual))


@pytest.mark.parametrize("reason",["closed","missing_day","empty_stock"])
def test_plan_requires_usable_inputs(db,latest_date,reason):
    shop=db.get(Store,"S0001")
    if reason=="closed":
        shop.status="停业"
    elif reason=="missing_day":
        db.delete(metric(db,latest_date))
    else:
        for item in db.scalars(select(InventoryItem).filter_by(store_id=shop.id)):
            db.delete(item)
    db.flush()
    with pytest.raises(ValueError,match="停业|POS|库存"):
        scheduling.compute_advice(db,shop,latest_date+timedelta(days=1),use_llm=False)


@pytest.mark.parametrize("follow",["那前天呢","换成前天的","改查前天"])
def test_date_only_direct(db,latest_date,follow):
    model=Mock(active_provider="dify")
    kwargs=dict(scope={"type":"store","value":"S0001"},session_id=uuid4().hex,role="manager",gateway=model)
    qa.ask(db,query="昨日本店订单量",**kwargs)
    result=qa.ask(db,query=follow,**kwargs)
    expected=latest_date-timedelta(days=1)
    assert result["hit"] and result["parsed"]["metrics"]==["orders"]
    assert result["parsed"]["date_range"]["end"]==str(expected)
    assert result["timings"]["route"]=="direct"
    model.generate_json.assert_not_called()
    model.generate_text.assert_not_called()
