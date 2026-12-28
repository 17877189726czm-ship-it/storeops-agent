import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..config import settings
from ..models import WorkflowRun, QaLog
from ..schemas import AskRequest
from ..services.workflows import run
from ..services import chatflow


class ChatflowRequest(AskRequest):
    model_config = {"extra": "forbid"}

router = APIRouter(prefix="/api/workflows", tags=["workflows"])


@router.get("/chatflow")
def chatflow_status(db: Session = Depends(get_db)):
    if not chatflow.available(db):
        return {"available": False}
    timeout = chatflow.cloud_timeout()
    return {"available": True, "wait_ms": int(1000 * (timeout.connect + timeout.write + timeout.read + 10))}


@router.post("/chatflow")
def send_chatflow(payload: ChatflowRequest, db: Session = Depends(get_db)):
    if not chatflow.available(db):
        raise HTTPException(403, "当前账号未开通 Dify 云端工作流")
    payload, sid = auth.bind_question(db, payload)
    return chatflow.send(db, payload, sid)


@router.post("/run")
def start(payload: AskRequest, local_only: bool = True, db: Session=Depends(get_db)):
    try:
        payload, sid = auth.bind_question(db, payload)
        result = run(db,payload,local_only=local_only or not settings.workflow_cloud_enabled)
        if sid:
            result["session_id"] = sid
        return result
    except PermissionError as exc:
        raise HTTPException(403,str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


@router.get("/runs")
def recent(db: Session=Depends(get_db)):
    rows = db.execute(select(WorkflowRun,QaLog).join(QaLog,QaLog.id==WorkflowRun.log_id)
                      .order_by(WorkflowRun.created_at.desc()).limit(50))
    return [dict(id=w.id,created_at=w.created_at,status=w.status,steps=json.loads(w.steps_json),
                 query=q.query,mode=q.mode,latency_ms=q.latency_ms,feedback=q.feedback) for w,q in rows]


@router.get("/stats")
def stats(db: Session=Depends(get_db)):
    """累计执行统计。反馈比例只统计已评价记录，不等同于诊断采纳率。"""
    rows = db.execute(
        select(WorkflowRun.status, QaLog.feedback, func.count(), func.sum(QaLog.latency_ms))
        .join(QaLog, QaLog.id == WorkflowRun.log_id)
        .group_by(WorkflowRun.status, QaLog.feedback)
    )
    counts = dict(success=0, partial=0, clarify=0)
    total = elapsed = votes = up = 0
    for status, feedback, n, ms in rows:
        counts[status] = counts.get(status, 0) + n
        total += n
        elapsed += ms or 0
        if feedback in ("up", "down"):
            votes += n
            if feedback == "up":
                up += n
    traces = db.scalars(select(WorkflowRun.steps_json).order_by(WorkflowRun.created_at.desc()).limit(100)).all()
    events = [event for raw in traces for event in json.loads(raw)]
    calls = [e for e in events if e["provider"] in ("qwen","dify") and e["step"] in ("plan","summary")]
    failed = sum(e["status"]=="failed" for e in calls)
    tokens = [e["tokens"] for e in calls if type(e.get("tokens")) is int]
    model = dict(window_runs=len(traces), calls=len(calls), failures=failed,
                 failure_pct=round(failed*100/len(calls),1) if calls else None,
                 retries=sum(e.get("attempt",1)>1 for e in calls),
                 reported_tokens=sum(tokens) if tokens else None, token_samples=len(tokens),
                 avg_ms=round(sum(e["ms"] for e in calls)/len(calls)) if calls else None)
    return dict(model=model,total=total, counts=counts, feedback_count=votes,
                positive_pct=round(up*100/votes, 1) if votes else None,
                success_pct=round(counts["success"]*100/total, 1) if total else None,
                avg_ms=round(elapsed/total) if total else None)
