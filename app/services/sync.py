"""单进程串行同步。每页独立提交，完整成功后才推进全局水位。"""
from datetime import date, datetime, timedelta
from threading import Lock

from pydantic import ValidationError
from sqlalchemy import delete, insert, select

from ..cache import cache
from ..config import settings
from ..database import SessionLocal
from ..integrations.client import SourceClient
from ..integrations.schemas import CATALOG, Sales, Shop, Stock, SyncRequest
from ..models import DailyMetric, InventoryItem, Store
from ..sync_models import Checkpoint, Hourly, Movement, Order, SyncError, Task, Version

_lock = Lock()


def serialize(task):
    return {c.name: getattr(task,c.name) for c in Task.__table__.columns}


def reject(db, task, key, exc):
    if isinstance(exc, ValidationError):
        exc = exc.errors(include_input=False)[0]
    message = f"{key}: {exc}"[:400]
    db.add(SyncError(task_id=task.id, message=message))
    task.failed_count += 1
    task.error_message = message


def sync_shops(db, client, task, filters):
    count = 0
    for page in client.pages("stores", **filters):
        for raw in page:
            try:
                shop = Shop.model_validate(raw)
                db.merge(Store(**shop.model_dump()))
                count += 1
            except ValueError as exc:
                reject(db,task,"门店档案",exc)
        db.commit()
    if not count:
        raise ValueError("无匹配门店")


def flush_details(db, model, rows):
    for offset in range(0,len(rows),5000):
        db.execute(insert(model.__table__), rows[offset:offset+5000])


def apply_page(db, task, page, shops, snapshot):
    if not page:
        return
    source = task.source
    data = {}
    conflicts = set()
    for raw in page:
        task.total_count += 1
        try:
            row = (Sales if source == "pos" else Stock).model_validate(raw)
            key = (row.biz_date,row.store_id)
            if row.store_id not in shops or not task.start_date <= row.biz_date <= task.end_date:
                raise ValueError("门店或日期不在同步范围内")
            # 跨日冲正只允许显式 POS 补同步。
            correction = source=="pos" and task.sync_type=="manual" and row.updated_at.date()>row.biz_date
            if row.updated_at.tzinfo or row.updated_at > snapshot or (row.updated_at.date()!=row.biz_date and not correction):
                raise ValueError("无效源版本")
            if key in conflicts:
                continue
            if key in data and data[key].updated_at == row.updated_at and data[key] != row:
                conflicts.add(key)
                del data[key]
                raise ValueError("同页存在相同版本的冲突快照，请核实上游后重试")
            if key not in data or data[key].updated_at < row.updated_at:
                data[key] = row
        except ValueError as exc:
            label = f"{raw.get('store_id')} {raw.get('biz_date')}" if isinstance(raw,dict) else "无效行"
            reject(db,task,label,exc)
    if not data:
        return
    dates = {d for d,s in data}
    ids = {s for d,s in data}
    versions = {(v.biz_date,v.store_id):v for v in db.scalars(select(Version).where(
        Version.source==source, Version.biz_date.in_(dates), Version.store_id.in_(ids)))}
    daily = {(m.biz_date,m.store_id):m for m in db.scalars(select(DailyMetric).where(
        DailyMetric.biz_date.in_(dates), DailyMetric.store_id.in_(ids)))}
    inventory = {}
    if source == "inventory" and task.end_date in dates:
        inventory = {(i.store_id,i.ingredient):i for i in db.scalars(
            select(InventoryItem).where(InventoryItem.store_id.in_(ids)))}
    hours, orders, movements = [], [], []
    for key,row in data.items():
        day,sid = key
        version = versions.get(key)
        if version and version.stamp >= row.updated_at:
            continue
        metric = daily.get(key)
        if not metric and source == "inventory":
            reject(db,task,key,"缺少 POS 日数据，请先补同步 POS")
            continue
        if metric and metric.source != "HTTP":
            reject(db, task, key, "已有非接入数据，禁止覆盖")
            continue
        if version:
            for model in ([Order,Hourly] if source == "pos" else [Movement]):
                db.execute(delete(model).where(model.biz_date==day,model.store_id==sid))
            task.updated_count += 1
        else:
            version = Version(source=source,biz_date=day,store_id=sid)
            db.add(version)
            task.inserted_count += 1
        version.stamp = row.updated_at
        if source == "pos":
            if metric is None:
                metric = DailyMetric(store_id=sid,biz_date=day,source="HTTP")
                db.add(metric)
            metric.revenue = (row.gross-row.discount-row.refund)/100
            metric.orders = len(row.order_cents)
            metric.traffic = sum(h.traffic for h in row.hours)
            metric.on_duty_staff = row.staff
            metric.updated_at = row.updated_at
            hours.extend(dict(store_id=sid,biz_date=day,**h.model_dump()) for h in row.hours)
            orders.extend(dict(store_id=sid,biz_date=day,sequence=i,cents=c) for i,c in enumerate(row.order_cents))
        else:
            metric.waste_cost = round(sum(i.cost*i.waste for i in row.items),2)
            for item in row.items:
                name = item.ingredient
                movements.append(dict(store_id=sid,biz_date=day,ingredient=name,inbound=item.inbound,
                                      opening=item.opening,closing=item.stock,
                                      outbound=item.outbound,waste=item.waste,cost=item.cost))
                if day != task.end_date:
                    continue
                obj = inventory.get((sid,name))
                if obj and obj.updated_date > day:
                    continue
                if obj is None:
                    obj = InventoryItem(store_id=sid,ingredient=name)
                    db.add(obj)
                meta = CATALOG[name]
                for field in ("category","unit","usage_per_order","shelf_life_days","target_coverage_days"):
                    setattr(obj,field,meta[field])
                obj.updated_date, obj.stock_qty = day,item.stock
                obj.avg_daily_usage, obj.unit_cost = item.daily,item.cost
    flush_details(db,Hourly,hours)
    flush_details(db,Order,orders)
    flush_details(db,Movement,movements)


def run_source(db, request, source):
    cp = db.get(Checkpoint,source)
    end = request.end_date or date.today()
    inc = request.sync_type == "incremental" and cp is not None
    start = request.start_date or (cp.stamp.date() if inc else end-timedelta(days=settings.seed_days))
    mode = "full" if not inc and request.sync_type == "incremental" else request.sync_type
    task = Task(source=source,sync_type=mode,start_date=start,end_date=end,
                region=request.region,store_id=request.store_id)
    db.add(task)
    db.commit()
    client = None
    try:
        client = SourceClient(source)
        filters = dict(region=request.region,store_id=request.store_id)
        if db.scalar(select(DailyMetric.id).where(DailyMetric.source != "HTTP").limit(1)):
            raise ValueError("该库已有非接入经营数据，请切换到独立数据库")
        if source == "pos" and (not inc or start < end):
            sync_shops(db,client,task,filters)
        shops = {s.id for s in db.scalars(select(Store)) if (not request.region or s.region==request.region)
                 and (not request.store_id or s.id==request.store_id)}
        if not shops:
            raise ValueError("请先同步 POS 门店档案")
        params = dict(start_date=start,end_date=end,**filters)
        if inc:
            params["since"] = cp.stamp.isoformat()
        resource = "sales/daily" if source == "pos" else "inventory"
        for page in client.pages(resource,**params):
            if cp and client.snapshot < cp.stamp:
                raise ValueError("上游快照早于上次同步时间")
            apply_page(db,task,page,shops,client.snapshot)
            db.commit()
        if not inc and not task.total_count:
            raise ValueError("上游未返回任何经营数据")
        if cp and client.snapshot < cp.stamp:
            raise ValueError("上游快照早于上次同步时间")
        if not task.failed_count and request.sync_type != "manual":
            db.merge(Checkpoint(source=source,stamp=client.snapshot))
        task.status = "success" if not task.failed_count else ("partial" if task.inserted_count+task.updated_count else "failed")
    except Exception as exc:
        db.rollback()
        task.status = "failed"
        reject(db,task,source,f"{type(exc).__name__}: {str(exc)[:250]}")
    finally:
        if client is not None:
            client.http.close()
    task.finished_at = datetime.now()
    db.commit()
    for prefix in ("overview:","diag:","meta"):
        cache.invalidate_prefix(prefix)
    return serialize(task)


def run_sync(request: SyncRequest):
    if not settings.sync_enabled or not settings.sync_api_key:
        raise RuntimeError("未启用接入，请使用 scripts/start_demo.py 或配置同步凭据")
    if not _lock.acquire(blocking=False):
        raise RuntimeError("同步任务执行中，请稍后再试")
    try:
        with SessionLocal() as db:
            sources = ["pos","inventory"] if request.source=="all" else [request.source]
            return [run_source(db,request,s) for s in sources]
    finally:
        _lock.release()
