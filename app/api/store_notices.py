from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AdviceDecision, StoreNotice, QaLog
from ..services.store_notices import STATES, compose, deliver, target
from .chatflow_actions import (SessionRequest, LABEL, events, metadata, owner, records, save_decision)

router = APIRouter(prefix="/api/workflows/chatflow", tags=["企微通知"])


class NoticeRequest(SessionRequest):
    mode: Literal["preview","simulate","live"] = "preview"
    delay: Literal[0, 5, 30] = 0


def view(db, msg, decisions=None):
    if decisions is None:
        event = db.scalar(events(msg.account_id, msg.store_id).where(AdviceDecision.log_id==msg.log_id).limit(1))
        decision = LABEL[event.decision] if event else "待处理"
    else:
        decision = decisions.get(msg.log_id, "待处理")
    return dict(id=msg.id, log_id=msg.log_id, content=msg.content, mode=msg.mode, state=msg.state,
                label=STATES[msg.state], attempts=msg.attempts, detail=msg.detail,
                due=msg.due.strftime("%Y-%m-%d %H:%M:%S"),
                decision=decision)


def owned(account, store):
    return select(StoreNotice).where(StoreNotice.account_id==account, StoreNotice.store_id==store)


@router.get("/notices")
def inbox(db: Session = Depends(get_db)):
    account, store = owner(db)
    rows = db.scalars(owned(account,store).order_by(StoreNotice.id.desc()).limit(50)).all()
    decisions = {}
    if rows:
        for event in db.scalars(events(account,store).where(AdviceDecision.log_id.in_([m.log_id for m in rows]))):
            decisions.setdefault(event.log_id, LABEL[event.decision])
    return dict(store=store, mode=target(store)[0], items=[view(db,m,decisions) for m in rows])


@router.post("/{log_id}/notice")
def create(log_id: int, payload: NoticeRequest, db: Session = Depends(get_db)):
    account, store = owner(db)
    log = db.scalar(records(db,payload.session_id).where(QaLog.id==log_id))
    advice = metadata(log,store).get("advice") if log else None
    if not advice:
        raise HTTPException(404, "未找到本店建议")
    mode, destination = target(store)
    content = compose(log, store, advice)
    if payload.mode == "preview":
        return dict(store=store, mode=mode, content=content)
    if mode != payload.mode:
        raise HTTPException(409, "推送模式已变化，请重新预览")
    msg = StoreNotice(account_id=account, store_id=store, log_id=log.id, mode=mode,
                      destination=destination, content=content, state="queued",
                      due=datetime.now()+timedelta(minutes=payload.delay))
    db.add(msg)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(owned(account, store).where(StoreNotice.log_id==log_id, StoreNotice.mode==mode))
        if not existing:
            raise
        return dict(view(db,existing), duplicate=True)
    if not payload.delay:
        deliver(db,msg.id)
        db.refresh(msg)
    return view(db,msg)


@router.post("/notices/{notice_id}/action")
def action(notice_id: int, action: Literal["cancel","adopt","decline","undo"], db: Session = Depends(get_db)):
    account, store = owner(db)
    msg = db.scalar(owned(account,store).where(StoreNotice.id==notice_id))
    if not msg:
        raise HTTPException(404, "未找到本店通知")
    if action == "cancel":
        result = db.execute(update(StoreNotice).where(StoreNotice.id==msg.id,
            StoreNotice.state.in_(("queued","retry"))).values(state="cancelled", detail="店长取消"))
        db.commit()
        if not result.rowcount:
            raise HTTPException(409, "当前状态无法取消，请刷新")
        return view(db,msg)
    if msg.state not in ("simulated","sent","unknown"):
        raise HTTPException(409,"请先核对发送状态")
    log = db.get(QaLog,msg.log_id)
    if not log or not log.session_id.startswith(account+"."):
        raise HTTPException(404,"未找到建议")
    return save_decision(db,account,store,log.id,metadata(log,store)["advice"],action)
