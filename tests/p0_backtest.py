"""Sequential one-day-ahead backtest, using simulated POS and inventory feeds only."""
import csv
import pytest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base
from app.models import Store
from app.services.scheduling import compute_advice, ORDERS_PER_STAFF_HOUR
from app.services.sync import apply_page
from app.sync_models import Task
from mock_services.source import profiles, generate


@pytest.mark.parametrize("start", [date(2026,6,1),date(2025,6,1)])
def test_rolling_forecast(start):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    data = profiles(42,10)
    history = {p["id"]:[] for p in data}
    results = []
    with Session(engine,expire_on_commit=False,autoflush=False) as db:
        shops = {p["id"]:Store(**{c.name:p[c.name] for c in Store.__table__.columns}) for p in data}
        db.add_all(shops.values())
        db.commit()
        for offset in range(180):
            day = start+timedelta(days=offset)
            stamp = datetime.combine(day,time(23,59))
            # Until every prediction is made the database contains only earlier days.
            forecasts = {sid:compute_advice(db,s,day,use_llm=False) for sid,s in shops.items()} if offset>=28 else {}
            sales = [generate(p,day,stamp,"pos") for p in data]
            stocks = [generate(p,day,stamp,"inventory") for p in data]
            for sale,stock in zip(sales,stocks,strict=True):
                sid = sale["store_id"]
                prior = history[sid]
                hours = sale["hours"]
                actual = sum(h["traffic"] for h in hours)
                if forecasts:
                    pred = forecasts[sid]
                    staffing = {h["hour"]:h["suggested_staff"] for h in pred["hourly"]}
                    top = sorted(hours,key=lambda h:-h["orders"])[:2]
                    peaks = {h["hour"] for h in pred["peaks"]}
                    items = {r["ingredient"]:r for r in stock["items"]}
                    lack = excess = 0
                    assert len(pred["purchase"])==len(items)==7
                    for item in pred["purchase"]:
                        obs = items[item["ingredient"]]
                        assert abs(obs["opening"]-item["stock_qty"])<.0001
                        available = item["stock_qty"]+item["suggested_purchase"]
                        lack += available+.0001 < obs["outbound"]+obs["waste"]
                        excess += available > obs["outbound"]*item["shelf_life_days"]+.0001
                    results.append(dict(day=str(day),store=sid,actual=actual,yesterday=prior[-1],
                        last_week=prior[-7],same_weekday=round(mean(prior[-28::7])),
                        forecast=pred["forecast_traffic"],orders=len(sale["order_cents"]),
                        forecast_orders=pred["forecast_orders"],peak_hits=sum(h["hour"] in peaks for h in top),
                        short_hours=sum(h["orders"]>staffing[h["hour"]]*ORDERS_PER_STAFF_HOUR for h in hours),
                        shortage=lack,excess=excess))
                prior.append(actual)
            for source,rows in (("pos",sales),("inventory",stocks)):
                task=Task(source=source,start_date=day,end_date=day)
                db.add(task)
                db.flush()
                apply_page(db,task,rows,shops,stamp)
                db.commit()
                assert task.inserted_count==len(shops) and not task.failed_count
    engine.dispose()
    assert len(results)==1520
    out=Path(f"eval/reports/forecast-{start.year}.csv")
    out.parent.mkdir(exist_ok=True)
    with out.open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=results[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    for key in ("yesterday","last_week","same_weekday","forecast","forecast_orders"):
        label="orders" if key=="forecast_orders" else "actual"
        err=sum(abs(r[key]-r[label]) for r in results)
        print(key,"MAE",round(err/len(results),2),"WAPE",round(100*err/sum(r[label] for r in results),2))
    for key,den in (("peak_hits",2),("short_hours",12),("shortage",7),("excess",7)):
        count=sum(r[key] for r in results)
        print(key,count,len(results)*den,round(count*100/len(results)/den,2))
