"""数据接入中心。"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Store
from ..services.sync import SourceClient, SyncRequest, run_sync, serialize
from ..sync_models import Checkpoint, SyncError, Task

router = APIRouter(prefix="/api/sync",tags=["sync"])


@router.get("/status")
def status(db: Session = Depends(get_db)):
    tasks = db.scalars(select(Task).order_by(Task.id.desc()).limit(30)).all()
    today = db.scalars(select(Task).where(Task.started_at >= date.today())).all()
    done = [t for t in today if t.status != "running"]
    return dict(enabled=settings.sync_enabled, scheduled=settings.scheduler_enabled and settings.sync_enabled,
                today=date.today(), stores=db.scalar(select(func.count()).select_from(Store)),
                tasks=[serialize(t) for t in tasks],
                checkpoints={cp.source:cp.stamp for cp in db.scalars(select(Checkpoint))},
                intervals={"pos":settings.pos_minutes,"inventory":settings.inventory_minutes},
                runs=len(today),success=sum(t.status=="success" for t in done),finished=len(done),
                writes=sum(t.inserted_count+t.updated_count for t in today),
                errors=sum(t.failed_count for t in today))


@router.get("/tasks/{task_id}")
def details(task_id: int, db: Session = Depends(get_db)):
    task = db.get(Task,task_id)
    if not task:
        raise HTTPException(404,"任务不存在")
    errors = db.scalars(select(SyncError.message).where(SyncError.task_id==task_id).limit(100)).all()
    return dict(task=serialize(task), errors=errors)


@router.post("/test/{source}")
def check(source: str):
    if source not in ("pos","inventory") or not settings.sync_enabled:
        raise HTTPException(400,"请先启用接入并选择有效数据源")
    client = SourceClient(source)
    try:
        health = client.get("/health")
        resource = "stores" if source=="pos" else "inventory"
        client.get("/api/v1/"+resource,size=1)
        return {"ok":health.get("source")==source and health.get("status")=="ok"}
    except Exception:
        raise HTTPException(502,"连接失败，请检查上游服务和接入凭据") from None
    finally:
        client.http.close()


@router.post("/run")
def run(request: SyncRequest):
    try:
        return {"tasks":run_sync(request)}
    except RuntimeError as exc:
        raise HTTPException(409,str(exc)) from None
