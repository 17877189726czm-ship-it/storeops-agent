"""Commit a complete time window and its cursor together. Isolated from RMB tables."""
import time
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import Column, Integer, JSON, String, select
from sqlalchemy.orm import Session

from ..database import Base
from ..integrations.square import stamp
from .square_snapshot import SquareSnapshot, require, timestamp


class Payment(Base):
    __tablename__ = "square_sandbox_payments"
    uid = Column(String(64), primary_key=True)
    location = Column(String(64), nullable=False, index=True)
    payload = Column(JSON, nullable=False)


class Progress(Base):
    __tablename__ = "square_sandbox_progress"
    location = Column(String(64), primary_key=True)
    origin = Column(String(32), nullable=False)
    through = Column(String(32), nullable=False)
    zone = Column(String(64), nullable=False)
    inventory = Column(JSON)
    revision = Column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": revision}


class SyncLog(Base):
    __tablename__ = "square_sandbox_runs"
    id = Column(Integer, primary_key=True)
    location = Column(String(64), nullable=False, index=True)
    details = Column(JSON, nullable=False)


def install(engine):
    Base.metadata.create_all(engine, tables=[t.__table__ for t in (Payment, Progress, SyncLog, SquareSnapshot)])


def payment_key(loc, pid):
    return sha256(f"{loc}/{pid}".encode()).hexdigest()


def reconcile(db, loc, origin, end):
    """Check identity and gross amount only. Later refunds can change the net."""
    checked = 0
    for snapshot in db.scalars(select(SquareSnapshot.payload).where(SquareSnapshot.location_id == loc)):
        for source in snapshot["transactions"]:
            if origin <= timestamp(source["paid_at"]) < end:
                row = db.get(Payment, payment_key(loc, source["payment_id"]))
                require(row is not None and row.payload["order_id"] == source["order_id"]
                        and row.payload["gross_cents"] == source["gross_cents"],
                        "已验收批次出现漏单或金额不符，未推进同步进度")
                checked += 1
    return checked


def report(db, loc):
    cp = db.get(Progress, loc)
    if cp is None or cp.location != loc:
        return None
    days = {}
    orders = set()
    fields = ("gross_cents", "refunded_cents", "pending_cents", "net_cents")
    def empty():
        return dict(paid_orders=0, payments=0, sold=0, **dict.fromkeys(fields, 0))
    for row in db.scalars(select(Payment.payload).where(Payment.location == loc)
                          .order_by(Payment.uid).execution_options(yield_per=500)):
        day = days.setdefault(row["business_date"], empty())
        day["payments"] += 1
        if row["order_id"] not in orders:
            orders.add(row["order_id"])
            day["paid_orders"] += 1
            day["sold"] += row["sold"]
        for field in fields:
            day[field] += row[field]
    total = {k: sum(day[k] for day in days.values()) for k in empty()}
    logs = list(db.scalars(select(SyncLog.details).where(SyncLog.location == loc)
                           .order_by(SyncLog.id.desc()).limit(10)))
    return dict(source="square_sandbox", scope="completed_payments", location_id=loc,
                currency="USD", timezone=cp.zone, refund_basis="original_payment_date",
                since=cp.origin, through=cp.through, daily=days, summary=total, recent_runs=logs,
                current_inventory=cp.inventory)


def sync(engine, api, since=None, until=None, replay_from=None):
    install(engine)
    loc = api.loc
    require(len(loc) <= 64, "门店 ID 过长")
    now = timestamp(stamp(datetime.now(timezone.utc)))
    stop = timestamp(stamp(until)) if until else now
    require(stop <= now, "不能推进到未来时间")
    with Session(engine) as db:
        cp = db.get(Progress, loc)
        require(not cp or cp.location == loc, "门店 ID 大小写不匹配")
        origin = timestamp(cp.origin) if cp else since or now - timedelta(days=7)
        origin = timestamp(stamp(origin))
        require(not since or stamp(since) == stamp(origin), "该门店已有起点，续跑请省略 --since")
        cursor = timestamp(cp.through) if cp else origin
        version = cp.revision if cp else None
    require(origin < stop and stop >= cursor, "结束时间须晚于起点且不早于已有水位")
    zone = None
    while True:
        t0 = time.monotonic()
        calls, retries = api.calls, api.retries
        start = max(origin, replay_from or cursor - timedelta(minutes=5))
        end = min(cursor + timedelta(days=1), stop)
        log = dict(start=stamp(start), end=stamp(end), at=stamp(datetime.now(timezone.utc)))
        def record(session, status, **meta):
            info = dict(log, status=status, ms=round((time.monotonic()-t0)*1000),
                        requests=api.calls-calls, retries=api.retries-retries, **meta)
            session.add(SyncLog(location=loc, details=info))
        try:
            zone = zone or api.site()
            rows = api.fetch(origin, start, end, zone)
            inventory = api.inventory() if end == stop else None
            inserted = updated = 0
            with Session(engine, autoflush=False) as db, db.begin():
                cp = db.get(Progress, loc, with_for_update=True)
                require((cp.revision if cp else None) == version, "另一个同步任务已提交，请重新运行")
                if not cp:
                    cp = Progress(location=loc, origin=stamp(origin), zone=zone, through=stamp(end))
                    db.add(cp)
                require(cp.zone == zone, "门店时区已变，请先核对历史营业日")
                for pid, payload in rows.items():
                    uid = payment_key(loc, pid)
                    old = db.get(Payment, uid)
                    if old is None:
                        db.add(Payment(uid=uid, location=loc, payload=payload))
                        inserted += 1
                    elif old.payload != payload:
                        require(old.payload["updated_at"] <= payload["updated_at"], "上游支付版本倒退")
                        old.payload = payload
                        updated += 1
                cp.through = stamp(end)
                if inventory is not None:
                    cp.inventory = inventory
                cp.revision = (version or 0) + 1
                db.flush()
                verified = reconcile(db, loc, origin, end)
                record(db, "success", received=len(rows), inserted=inserted, updated=updated,
                       unchanged=len(rows)-inserted-updated, verified=verified)
                db.flush()
                version = cp.revision
        except Exception as exc:
            with Session(engine) as db, db.begin():
                record(db, "failed", error=type(exc).__name__,
                       reason=str(exc) if type(exc) is RuntimeError and str(exc).startswith("Square ") else "未提交，保留上次成功水位")
            raise
        print(f"{stamp(end)} 新增 {inserted}，修正 {updated}，未变 {len(rows)-inserted-updated}。", flush=True)
        if end == stop:
            break
        cursor = end
    with Session(engine) as db:
        return report(db, loc)
