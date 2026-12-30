"""Read only the requested scope. Global sync checkpoints are not store timestamps."""
from datetime import timedelta
from sqlalchemy import case, func, select

from ..models import DailyMetric, InventoryItem, DiagnosisRecord, StoreFollowup
from ..sync_models import Hourly, Version
from .diagnosis import SEVERITY_ORDER
from .metrics import get_store_scope
from .sync_plan import timing


def priorities(db, sources, names, sales_ids, rows):
    """Each source contributes at most one item. Never infer a healthy store from no records."""
    def unreliable(source):
        return (not source["day"] or source["covered"] < len(names) or source["stale"]
                or source.get("status") in {"partial", "failed"})

    if not names:
        return []
    tasks = []
    inv, pos = sources["inventory"], sources["pos"]
    if unreliable(inv) or any(row["day"] != inv["day"] for row in rows):
        tasks.append(dict(kind="check_stock", day=inv["day"]))
    else:
        # Shortage first. For excess stock compare the excess over shelf life, not total days.
        low = [r for r in rows if r["risk"] == "low" and not r.get("followed")]
        over = [r for r in rows if r["risk"] == "over" and not r.get("followed")]
        item = min(low, key=lambda r: r["days"], default=None)
        if not item and over:
            item = max(over, key=lambda r: r["days"] - r["shelf_life"])
        if item:
            tasks.append(dict(kind=item["risk"], store_id=item["id"], store=item["store"],
                              day=item["day"], ingredient=item["name"], days=item["days"],
                              shelf_life=item["shelf_life"]))
        elif any(r["risk"] == "unknown" for r in rows):
            tasks.append(dict(kind="unknown", day=inv["day"]))

    if unreliable(pos):
        tasks.append(dict(kind="check_sales", day=pos["day"]))
    elif sales_ids:
        record = DiagnosisRecord
        rank = case(SEVERITY_ORDER, value=record.severity, else_=0)
        pending = db.execute(select(record.id, record.store_id, record.rule_name, record.severity)
            .where(record.store_id.in_(sales_ids), record.biz_date == pos["day"],
                   record.status == "待处理")
            .order_by(rank.desc(), record.id).limit(1)).first()
        if pending:
            tasks.append(dict(kind="diagnosis", record_id=pending.id, store_id=pending.store_id,
                              store=names[pending.store_id], day=pos["day"],
                              rule=pending.rule_name, severity=pending.severity))

    def priority(task):
        if task["kind"].startswith("check_"):
            return 0
        if task["kind"] == "low":
            return 1
        if task.get("severity") == "高":
            return 2
        return 3 if task["kind"] == "over" else 4
    return sorted(tasks, key=priority)


def stock_risk(item):
    days = item.stock_qty / item.avg_daily_usage if item.avg_daily_usage > 0 else None
    kind = ("unknown" if days is None else "low" if days < .8 else
            "over" if days > item.shelf_life_days else "ok")
    return days, kind


def snapshot(db, region, store_id, detail=False):
    info = timing(db)
    names = {s.id: s.name for s in get_store_scope(db, region=region, store_id=store_id)}
    ids = list(names)
    today = info["now"].date()
    day = db.scalar(select(func.max(DailyMetric.biz_date)).where(
        DailyMetric.store_id.in_(ids), DailyMetric.biz_date <= today))
    sales = list(db.scalars(select(DailyMetric).where(
        DailyMetric.store_id.in_(ids), DailyMetric.biz_date == day).order_by(DailyMetric.revenue.desc())))
    items = list(db.scalars(select(InventoryItem).where(InventoryItem.store_id.in_(ids))))
    stock_day = max((i.updated_date for i in items), default=None)
    low, over, rows = set(), set(), []
    for i in items:
        days, risk = stock_risk(i)
        if risk == "low":
            low.add(i.store_id)
        if risk == "over":
            over.add(i.store_id)
        rows.append(dict(store=names[i.store_id], id=i.store_id, name=i.ingredient,
                         qty=i.stock_qty, unit=i.unit, day=i.updated_date, days=days, risk=risk,
                         daily_usage=i.avg_daily_usage, shelf_life=i.shelf_life_days))
    rows.sort(key=lambda r: (r["days"] if r["days"] is not None else float("inf"), r["id"], r["name"]))
    # Use only timestamps for the displayed rows, never a global checkpoint or page refresh.
    clocks = {}
    for key, date, covered in (("pos", day, len(sales)),
                               ("inventory", stock_day, len({i.store_id for i in items if i.updated_date == stock_day}))):
        plan = info["sources"][key]
        if key == "pos":
            shown = {(m.store_id, m.biz_date) for m in sales}
        else:
            shown = {(i.store_id, i.updated_date) for i in items}
        if key == "pos" and not info["enabled"]:
            stamps = {(m.store_id, m.biz_date): m.updated_at for m in sales}
        else:
            sources = [key] if info["enabled"] else [key, "seed_inventory"]
            versions = db.scalars(select(Version).where(
                Version.source.in_(sources), Version.store_id.in_(ids),
                Version.biz_date.in_({d for _, d in shown})))
            stamps = {}
            for version in versions:
                pair = (version.store_id, version.biz_date)
                if pair in shown and (version.source == key or pair not in stamps):
                    stamps[pair] = version.stamp
        clocks[key] = stamps
        times = [stamp for stamp in stamps.values() if stamp is not None]
        oldest, newest = min(times, default=None), max(times, default=None)
        incomplete = len(times) < len(shown) or covered < len(ids)
        expired = not oldest or info["now"] - oldest > timedelta(minutes=plan["minutes"] * 2)
        plan.update(day=date, covered=covered, oldest=oldest, newest=newest,
                    time_incomplete=incomplete,
                    stale=info["enabled"] and (expired or date != today or incomplete
                          or (key == "inventory" and any(i.updated_date != date for i in items))))
    result = dict(timing=info, stores=len(ids), revenue=round(sum(s.revenue for s in sales), 2) if sales else None,
                  orders=sum(s.orders for s in sales) if sales else None, stock=len(rows),
                  low_stores=len(low), over_stores=len(over), low=sum(r["risk"] == "low" for r in rows),
                  over=sum(r["risk"] == "over" for r in rows), items=rows if detail else rows[:1])
    if not detail:
        done = set(db.execute(select(StoreFollowup.store_id, StoreFollowup.kind, StoreFollowup.subject)
            .where(StoreFollowup.day == stock_day, StoreFollowup.store_id.in_(ids),
                   StoreFollowup.kind.in_(["low", "over"]))).all())
        for row in rows:
            row["followed"] = (row["id"], row["risk"], row["name"]) in done
        result["priorities"] = priorities(db, info["sources"], names, [s.store_id for s in sales], rows)
    if detail:
        for row in rows:
            row["updated_at"] = clocks["inventory"].get((row["id"], row["day"]))
        result["sales"] = [dict(store=names[s.store_id], id=s.store_id, revenue=s.revenue,
                                updated_at=clocks["pos"].get((s.store_id, day)),
                                orders=s.orders, traffic=s.traffic) for s in sales]
        result["hours"] = [dict(hour=h, orders=n, revenue=c/100) for h,n,c in db.execute(
            select(Hourly.hour, func.sum(Hourly.orders), func.sum(Hourly.cents))
            .where(Hourly.store_id.in_(ids), Hourly.biz_date == day)
            .group_by(Hourly.hour).order_by(Hourly.hour))]
    return result
