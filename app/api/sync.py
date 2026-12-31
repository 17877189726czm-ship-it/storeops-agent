"""数据接入中心。"""
from datetime import date
from typing import Literal
from pydantic import BaseModel, Field
from ..sync_models import SyncPlan
from ..services.sync_plan import timing

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from ..services.square_snapshot import SquareSnapshot
from ..services.square_ledger import report as square_report
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Store
from ..services.sync import SourceClient, SyncRequest, run_sync, serialize
from ..sync_models import Checkpoint, SyncError, Task

router = APIRouter(prefix="/api/sync",tags=["sync"])


@router.get("/square/{location_id}/{batch_id}")
def square_batch(location_id: str, batch_id: str, request: Request, response: Response,
                 db: Session = Depends(get_db)):
    """Only sandbox batch data. With authentication enabled this route is admin-only."""
    if settings.auth_enabled:
        if getattr(db.info.get("account"), "role", None) != "admin":
            raise HTTPException(403, "仅管理员可查看沙箱批次")
    elif not request.client or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "未开启登录时仅限本机核对沙箱数据")
    response.headers["Cache-Control"] = "no-store"
    if batch_id == "ledger":
        data = square_report(db, location_id)
        if data is None:
            raise HTTPException(404, "尚未同步该门店的交易流水")
        return data
    row = db.get(SquareSnapshot, (location_id, batch_id))
    if not row or (row.location_id, row.batch_id) != (location_id, batch_id):
        raise HTTPException(404, "未找到 Square 沙箱批次，请检查同步状态")
    return row.payload


@router.get("/status")
def status(db: Session = Depends(get_db)):
    tasks = db.scalars(select(Task).order_by(Task.id.desc()).limit(30)).all()
    today = db.scalars(select(Task).where(Task.started_at >= date.today())).all()
    done = [t for t in today if t.status != "running"]
    info = timing(db)
    return dict(enabled=settings.sync_enabled, scheduled=info["scheduler"], timing=info,
                today=date.today(), stores=db.scalar(select(func.count()).select_from(Store)),
                tasks=[serialize(t) for t in tasks],
                checkpoints={cp.source:cp.stamp for cp in db.scalars(select(Checkpoint))},
                intervals={k:v["minutes"] for k,v in info["sources"].items()},
                runs=len(today),success=sum(t.status=="success" for t in done),finished=len(done),
                writes=sum(t.inserted_count+t.updated_count for t in today),
                errors=sum(t.failed_count for t in today))


class PlanInput(BaseModel):
    source: Literal["pos","inventory"]
    minutes: int = Field(ge=1, le=1440, strict=True)
    active: bool = Field(strict=True)


@router.post("/plan")
def update_plan(payload: PlanInput, db: Session = Depends(get_db)):
    if not timing(db)["scheduler"]:
        raise HTTPException(409, "请先在服务端开启接入和定时调度")
    db.merge(SyncPlan(**payload.model_dump()))
    db.commit()
    return timing(db)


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
