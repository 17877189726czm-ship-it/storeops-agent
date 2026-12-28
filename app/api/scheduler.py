"""定时任务路由：查看调度状态 / 最近运行记录 / 手动立即执行。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import SchedulerRunRequest
from ..services import scheduler as scheduler_service
from ..services.metrics import parse_iso_date

router = APIRouter(prefix="/api/scheduler", tags=["scheduler"])


@router.get("/status")
def status(db: Session = Depends(get_db)) -> dict:
    """调度器状态：是否启用/运行中、每日执行时间、下次执行时间、最近运行记录。"""
    return scheduler_service.scheduler_service.status(db)


@router.get("/runs")
def runs(limit: int = Query(default=10, ge=1, le=50), db: Session = Depends(get_db)) -> dict:
    """定时任务运行记录（按开始时间倒序）。"""
    items = scheduler_service.list_runs(db, limit=limit)
    return {"total": len(items), "items": items}


@router.post("/run")
def run_now(payload: SchedulerRunRequest | None = None, db: Session = Depends(get_db)) -> dict:
    """立即执行任务（默认诊断 → 集团日报复盘），用于演示与验证。"""
    payload = payload or SchedulerRunRequest()
    d = parse_iso_date(payload.date) if payload.date else None
    if payload.date and d is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    return scheduler_service.run_all_jobs(db, trigger="manual", jobs=payload.jobs, biz_date=d)
