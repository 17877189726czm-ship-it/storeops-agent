"""Shared schedule for the minute tick and the UI, in server local time."""
from datetime import datetime, timedelta

from sqlalchemy import select

from ..config import settings
from ..sync_models import Checkpoint, SyncPlan, Task


def plans(db):
    overrides = {p.source: p for p in db.scalars(select(SyncPlan))}
    result = {}
    for key, default in (("pos", settings.pos_minutes), ("inventory", settings.inventory_minutes)):
        p = overrides.get(key)
        result[key] = dict(minutes=p.minutes if p else default, active=bool(p.active) if p else True)
    return result


def next_tick(now, minutes):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    slot = (now.hour * 60 + now.minute) // minutes + 1
    return midnight + timedelta(minutes=min(1440, slot * minutes))


def timing(db):
    from .scheduler import scheduler_service
    now = datetime.now()
    scheduler = settings.sync_enabled and scheduler_service.running
    cfg = plans(db)
    for key, plan in cfg.items():
        cp = db.get(Checkpoint, key)
        last = db.scalar(select(Task).where(Task.source == key, Task.sync_type != "manual")
                         .order_by(Task.id.desc()).limit(1))
        active = scheduler and plan["active"]
        due = next_tick(now, plan["minutes"]) if active else None
        plan.update(running=active, snapshot=cp.stamp if cp else None,
                    status=last.status if last else None, next_at=due,
                    seconds=int((due - now).total_seconds()) if due else None)
    return dict(enabled=settings.sync_enabled, demo=settings.sync_demo, scheduler=scheduler,
                now=now, sources=cfg)
