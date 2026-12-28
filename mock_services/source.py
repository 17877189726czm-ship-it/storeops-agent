"""两个只读 HTTP 模拟源。按门店和营业日生成稳定明细，分页期间冻结时间。"""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import random
import secrets

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from app.config import settings
from app.defaults import INGREDIENTS
from app.seed import build_store_profiles, WEEKDAY_FACTORS
from app.services.metrics import get_holiday_factor
from app.services.scheduling import HOUR_PROFILES


@lru_cache
def profiles(seed, count):
    return build_store_profiles(random.Random(seed), count)


def generate(p, day, stamp, source):
    sid = p["id"]
    rng = random.Random(f"{sid}-{day}")
    volume = p["base_orders"] * WEEKDAY_FACTORS[day.weekday()] * get_holiday_factor(day)[0]
    anomaly = rng.randrange(12)
    if anomaly == 0:
        volume *= 0.60
    ticket = round(p["base_ticket"] * (72 if anomaly == 1 else 100))
    hours, amounts = [], []
    for h, share in HOUR_PROFILES[p["store_format"]].items():
        portion = min(1, max(0, stamp.hour + stamp.minute / 60 - h))
        expected = volume * share * rng.uniform(.89, 1.11)
        qty = round(round(expected) * portion)
        traffic = max(qty, round(expected / p["conversion"] * portion))
        cents = [ticket + (i % 5 - 2) * 120 for i in range(qty)]
        amounts.extend(cents)
        if portion:
            hours.append(dict(hour=h, orders=qty, traffic=traffic, cents=sum(cents)))
    common = dict(store_id=sid, biz_date=str(day), updated_at=stamp.isoformat())
    if source == "pos":
        discount = len(amounts) * 120
        refund = len(amounts) // 40 * 500
        return dict(**common, gross=sum(amounts)+discount+refund, discount=discount, refund=refund,
                    staff=p["staff_quota"], hours=hours, order_cents=amounts)
    items = []
    for i, ing in enumerate(INGREDIENTS):
        rate = ing["usage_per_order"]
        usage = p["base_orders"] * rate
        consumed = round(len(amounts)*rate, 3)
        waste = round(consumed * (.6 if anomaly == 2 else .12), 3)
        # 按日确定期初、次日期初，闭店时补齐差额，库存跨日连续。
        def opening(d):
            # 平滑调整日目标，避免月底或周期切换时凭空丢失库存。
            slot = (int(sid[1:])+i) % 7
            phase = (d.toordinal()+slot) % 12
            return round(usage * (1.1 + slot*.25 + abs(phase-6)*.05), 3)
        start = opening(day)
        end = opening(day+timedelta(days=1))
        inbound = max(0, round(end-start+consumed+waste, 3)) if stamp.hour >= 22 else 0
        stock = round(start+inbound-consumed-waste, 3)
        if stock < 0:
            inbound = round(inbound-stock, 3)
            stock = 0
        items.append(dict(ingredient=ing["ingredient"], unit=ing["unit"], opening=start, stock=stock,
                          inbound=inbound, outbound=consumed, waste=waste,
                          cost=ing["unit_cost"], daily=round(usage, 3)))
    return dict(**common, items=items)


def create_source(source):
    app = FastAPI(title=f"模拟 {source} 服务")
    paths = (["stores", "sales/daily", "sales/hourly", "orders", "traffic"] if source == "pos"
             else ["inventory"] + ["inventory/"+k for k in ("inbound","outbound","waste","consumption")])

    @app.get("/health")
    def health():
        return {"source": source, "status": "ok"}

    @app.get("/api/v1/{resource:path}")
    def fetch(resource: str, start_date: date | None = None, end_date: date | None = None,
              store_id: str = "", region: str = "", page: int = Query(1, ge=1),
              size: int = Query(100, ge=1, le=300), since: datetime | None = None,
              snapshot: datetime | None = None, x_api_key: str = Header("")):
        if not settings.sync_api_key or not secrets.compare_digest(x_api_key, settings.sync_api_key):
            raise HTTPException(401, "无效接入凭据")
        if resource not in paths:
            raise HTTPException(404)
        now = datetime.now()
        now = now.replace(minute=now.minute//5*5, second=0, microsecond=0)
        at = min(now, snapshot or now)
        first = start_date or at.date()
        last = end_date or first
        if not 0 <= (last-first).days <= 365 or last > at.date():
            raise HTTPException(422, "无效同步范围")
        shops = [p for p in profiles(settings.seed_random_seed, settings.seed_stores)
                 if (not store_id or store_id == p["id"]) and (not region or p["region"] == region)]
        days = []
        for n in range((last-first).days+1):
            day = first+timedelta(days=n)
            stamp = min(at, datetime.combine(day, time(23,59,59)))
            if not since or stamp > since:
                days.append((day, stamp))
        offset = (page-1)*size
        if resource == "stores":
            total = len(shops)
            rows = [{k:v for k,v in p.items() if k not in ("base_orders","base_ticket","conversion","waste_rate_base")}
                    for p in shops[offset:offset+size]]
        else:
            total = len(days)*len(shops)
            rows = []
            for idx in range(offset, min(offset+size, total)):
                p = shops[idx % len(shops)]
                day, stamp = days[idx // len(shops)]
                row = generate(p, day, stamp, source)
                if resource in ("sales/hourly", "traffic"):
                    row = dict(store_id=p["id"], biz_date=str(day), hours=row["hours"])
                elif resource == "orders":
                    row = dict(store_id=p["id"], biz_date=str(day), orders=[
                        dict(order_id=f"{p['id']}-{day}-{i}", cents=c) for i,c in enumerate(row["order_cents"])])
                elif resource.startswith("inventory/"):
                    key = resource.split("/")[1].replace("consumption","outbound")
                    row["items"] = [{k:v for k,v in it.items() if k in ("ingredient","unit",key)} for it in row["items"]]
                rows.append(row)
        return JSONResponse(dict(code=200, data=rows, total=total, more=offset+size<total, snapshot=at.isoformat()))

    return app
