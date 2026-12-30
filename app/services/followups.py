"""按门店、问题日期和主题跟进，保留实际执行记录。"""
from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..models import DailyMetric, DiagnosisRecord, InventoryItem, StoreFollowup
from .diagnosis import SEVERITY_ORDER, _invalidate_diag_cache
from .live import stock_risk
from .metrics import get_store_scope

SIZE = 12


class Action(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    store_id: str = Field(min_length=1, max_length=16)
    day: date
    kind: Literal["diagnosis", "low", "over"]
    subject: str = Field(min_length=1, max_length=40)
    action: str = Field(min_length=1, max_length=300)


def save(db, data):
    if data.day > date.today():
        raise HTTPException(422, "不能登记未来的异常")
    days = None
    if data.kind == "diagnosis":
        rec = db.scalar(select(DiagnosisRecord).filter_by(
            store_id=data.store_id, biz_date=data.day, rule_code=data.subject).with_for_update())
        if not rec or rec.status not in ("已采纳", "待处理"):
            raise HTTPException(409, "问题已处理或状态已变化，请刷新")
        title = rec.rule_name
        rec.status = "已执行"
    else:
        item = db.scalar(select(InventoryItem).filter_by(
            store_id=data.store_id, ingredient=data.subject, updated_date=data.day).with_for_update())
        if not item or stock_risk(item)[1] != data.kind:
            raise HTTPException(409, "库存风险已变化，请刷新")
        days = stock_risk(item)[0]
        title = item.ingredient + ("可能缺货" if data.kind == "low" else "可能积压")
    account = db.info.get("account")
    row = StoreFollowup(**data.model_dump(), title=title, stock_days=days,
                        actor=account.username if account else "本地演示")
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "该问题已有执行记录，请刷新查看") from None
    _invalidate_diag_cache()
    return {"id": row.id}


def outcome(row, metrics, inventory):
    executed = row.created_at.date()
    if row.kind != "diagnosis":
        item = inventory.get((row.store_id, row.subject))
        if not item or item.updated_date <= executed or item.updated_date > date.today():
            return "等待执行日之后的库存快照"
        days, risk = stock_risk(item)
        if days is None:
            return "新快照缺少日均用量，暂无法比较"
        label = {"ok": "当前无缺货或积压提示", "low": "仍需核对缺货风险", "over": "仍需核对积压风险"}
        return f"{item.updated_date} · 可用天数 {row.stock_days:.2f} → {days:.2f} · {label[risk]}"
    after = executed + timedelta(days=1)
    before = after - timedelta(days=7)
    if after >= date.today():
        return f"等待 {after} 营业日结束并上报数据"
    a, b = (metrics.get((row.store_id, day)) for day in (before, after))
    if not a or not b:
        return f"{before} 或 {after} 缺少数据，暂无法比较"

    def change(x, y, unit):
        if x is None or y is None:
            return "暂不可比"
        return f"{y-x:+,.2f}{unit}"

    def waste(m):
        return 100*m.waste_cost/m.revenue if m.revenue else None

    def ticket(m):
        return m.revenue/m.orders if m.orders else None

    return (f"{after} 对比 {before} · 营业额 {change(a.revenue,b.revenue,'元')} · "
            f"客流 {b.traffic-a.traffic:+d} 人 · 客单价 {change(ticket(a),ticket(b),'元')} · "
            f"损耗率 {change(waste(a),waste(b),' 个百分点')}")


def list_items(db, region, store_id, page, done):
    names = {s.id: s.name for s in get_store_scope(db, region=region, store_id=store_id)}
    ids = list(names)
    offset = (max(page, 1)-1)*SIZE
    history = select(StoreFollowup).where(StoreFollowup.store_id.in_(ids))
    if done:
        total = db.scalar(select(func.count()).select_from(history.subquery()))
        rows = db.scalars(history.order_by(StoreFollowup.id.desc()).offset(offset).limit(SIZE)).all()
        dates = {r.created_at.date()+timedelta(days=n) for r in rows if r.kind == "diagnosis" for n in (-6, 1)}
        metrics = {(m.store_id, m.biz_date): m for m in db.scalars(select(DailyMetric).where(
            DailyMetric.store_id.in_({r.store_id for r in rows}), DailyMetric.biz_date.in_(dates)))}
        inventory = {(i.store_id, i.ingredient): i for i in db.scalars(select(InventoryItem).where(
            InventoryItem.store_id.in_({r.store_id for r in rows if r.kind != "diagnosis"})))}
        return dict(total=total, items=[dict(store=names[r.store_id], day=r.day, title=r.title,
            action=r.action, actor=r.actor, created=r.created_at, outcome=outcome(r, metrics, inventory))
            for r in rows])

    items = []
    records = db.scalars(select(DiagnosisRecord).where(
        DiagnosisRecord.store_id.in_(ids), DiagnosisRecord.biz_date <= date.today(),
        DiagnosisRecord.status.in_(["待处理", "已采纳"])))
    for rec in records:
        items.append(dict(store_id=rec.store_id, day=rec.biz_date, kind="diagnosis",
            subject=rec.rule_code, title=rec.rule_name, hint=rec.suggestion,
            status="已采纳，待执行" if rec.adopted else "待处理", rank=SEVERITY_ORDER.get(rec.severity, 0)))
    stock = db.scalars(select(InventoryItem).where(InventoryItem.store_id.in_(ids))).all()
    days = {i.updated_date for i in stock}
    tracked = set(db.execute(select(StoreFollowup.store_id, StoreFollowup.day, StoreFollowup.kind,
        StoreFollowup.subject).where(StoreFollowup.store_id.in_(ids), StoreFollowup.day.in_(days))).all())
    for item in stock:
        days_left, kind = stock_risk(item)
        if kind not in ("low", "over") or (item.store_id, item.updated_date, kind, item.ingredient) in tracked:
            continue
        items.append(dict(store_id=item.store_id, day=item.updated_date, kind=kind, subject=item.ingredient,
            title=item.ingredient + ("可能缺货" if kind == "low" else "可能积压"),
            hint=f"快照预计可用 {days_left:.2f} 天，请先核对实际结存和在途数量。",
            status="待核对", rank=4 if kind == "low" else 2))
    items.sort(key=lambda i: (-i["rank"], -i["day"].toordinal(), i["store_id"], i["subject"]))
    return dict(total=len(items), items=[dict(i, store=names[i["store_id"]])
                for i in items[offset:offset+SIZE]])
