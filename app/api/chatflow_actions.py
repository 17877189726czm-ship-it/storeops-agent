"""15C 账号及门店隔离的建议处理记录和会话报告。"""
import json
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..models import AdviceDecision, QaLog
from ..services.chatflow import available, undated_metric
from ..services.chatflow_insights import (MISS_REASONS, miss_reason, missed_questions, summarize,
                                         export_csv, export_retests, reporting_window, store_metadata)
from ..services.export import MEDIA_MD, attachment_response, markdown_table

router = APIRouter(prefix="/api/workflows/chatflow", tags=["workflows"])
LABEL = {"adopt": "已采纳", "decline": "未采纳", "undo": "已撤销"}


class SessionRequest(BaseModel):
    model_config = {"extra": "forbid"}
    session_id: str = Field(min_length=1, max_length=64)


class DecisionRequest(SessionRequest):
    decision: Literal["adopt", "decline", "undo"]


class RetestRequest(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["pending", "passed", "failed"]


class AssessmentRequest(SessionRequest):
    result: Literal["hit", "miss", "clear"]
    reason: str | None = None


def owner(db):
    if not available(db):
        raise HTTPException(403, "当前账号未开通 Dify 云端工作流")
    return db.info["account"].id, db.info["scope"].value


def records(db, sid):
    return select(QaLog).where(
        QaLog.mode == "chatflow", QaLog.role == "manager",
        QaLog.session_id == auth.session_key(db, sid))


def metadata(log, store):
    data = json.loads(log.parsed_json)
    if data.get("scope_type") != "store" or data.get("scope_value") != store:
        raise HTTPException(404, "未找到本店记录")
    return data


@router.post("/{log_id}/assessment")
def assess(log_id: int, payload: AssessmentRequest, db: Session = Depends(get_db)):
    _, store = owner(db)
    log = db.scalar(records(db, payload.session_id).where(QaLog.id == log_id).with_for_update())
    if not log:
        raise HTTPException(404, "未找到本店回答")
    data = metadata(log, store)
    if data.get("assessable") is not True or data.get("advice"):
        raise HTTPException(422, "仅支持核对经营问数")
    if data.get("fallback") and payload.result == "hit":
        raise HTTPException(422, "服务异常回复不能标为命中")
    if payload.reason is not None and (payload.result != "miss" or payload.reason not in MISS_REASONS):
        raise HTTPException(422, "请仅为未命中回答选择预设原因")
    if payload.result != "miss" or payload.reason != data.get("miss_reason"):
        data.pop("retest", None)
        data.pop("retested_at", None)
    if payload.reason:
        data["miss_reason"] = payload.reason
    else:
        data.pop("miss_reason", None)
    if payload.result == "clear":
        data.pop("assessment", None)
    else:
        data["assessment"] = payload.result
    log.parsed_json = json.dumps(data, ensure_ascii=False)
    db.commit()
    return {"result": data.get("assessment"), "reason": data.get("miss_reason")}


@router.post("/{log_id}/retest")
def record_retest(log_id: int, payload: RetestRequest, db: Session = Depends(get_db)):
    account, store = owner(db)
    _, _, filters = reporting_window(account, 30)
    log = db.scalar(select(QaLog).where(*filters, QaLog.id == log_id).with_for_update())
    data = store_metadata(log.parsed_json, store) if log else None
    if not data:
        raise HTTPException(404, "未找到本店记录")
    if data.get("assessment") != "miss":
        raise HTTPException(409, "原问题已不在未命中列表，请刷新")
    if payload.status == "pending":
        data.pop("retest", None)
        data.pop("retested_at", None)
    else:
        data.update(retest=payload.status, retested_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    log.parsed_json = json.dumps(data, ensure_ascii=False)
    db.commit()
    return dict(status=payload.status, retested_at=data.get("retested_at"))


@router.get("/insights")
def insights(days: int = 7, db: Session = Depends(get_db)):
    return summarize(db, *owner(db), days)


@router.get("/insights/misses")
def misses(response: Response, days: int = 7, reason: str | None = None,
           status: Literal["pending", "passed", "failed"] | None = None,
           before: int | None = Query(None, gt=0, le=9007199254740991), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    account, store = owner(db)
    page = missed_questions(db, account, store, days, reason, before, status)
    for item in page["items"]:
        metric = undated_metric(item["query"], store)
        if metric and item["date_source"] in ("history", "data_end"):
            try:
                day = date.fromisoformat(item["resolved_day"])
            except (TypeError, ValueError):
                continue
            item["dated_query"] = f"查询{store}在{day}的{metric}"
    return page


@router.get("/insights.csv")
def insights_csv(days: int = 7, report: Literal["usage", "retests"] = "usage", db: Session = Depends(get_db)):
    data = summarize(db, *owner(db), days)
    return export_retests(data) if report == "retests" else export_csv(data)


def events(account, store):
    return select(AdviceDecision).where(
        AdviceDecision.account_id == account, AdviceDecision.store_id == store
    ).order_by(AdviceDecision.id.desc())


def describe(event, advice):
    return dict(log_id=event.log_id, kind=advice["kind"], day=advice["day"],
                decision=event.decision, label=LABEL[event.decision],
                time=event.created_at.strftime("%Y-%m-%d %H:%M:%S"))


@router.post("/{log_id}/decision")
def decide(log_id: int, payload: DecisionRequest, db: Session = Depends(get_db)):
    account, store = owner(db)
    log = db.scalar(records(db, payload.session_id).where(QaLog.id == log_id))
    advice = metadata(log, store).get("advice") if log else None
    if not advice:
        raise HTTPException(404, "未找到可处理的本店建议")
    return save_decision(db, account, store, log_id, advice, payload.decision)


def save_decision(db, account, store, log_id, advice, choice):
    previous = db.scalar(events(account, store).where(AdviceDecision.log_id == log_id).limit(1))
    if previous and previous.decision == choice:
        return describe(previous, advice)
    if not previous and choice == "undo":
        raise HTTPException(409, "当前没有可撤销的记录")
    event = AdviceDecision(account_id=account, store_id=store, log_id=log_id, decision=choice)
    db.add(event)
    db.commit()
    return describe(event, advice)


@router.get("/decisions")
def history(db: Session = Depends(get_db)):
    account, store = owner(db)
    rows = db.execute(events(account, store).add_columns(QaLog).join(QaLog, QaLog.id == AdviceDecision.log_id)
                      .where(QaLog.mode == "chatflow").limit(20))
    return [describe(event, metadata(log, store)["advice"]) for event, log in rows]


@router.post("/report")
def report(payload: SessionRequest, db: Session = Depends(get_db)):
    account, store = owner(db)
    query = records(db, payload.session_id)
    logs = db.scalars(query.order_by(QaLog.id)).all()
    if not logs:
        raise HTTPException(404, "当前会话没有可导出的经营记录")
    latest = {}
    for event in db.scalars(events(account, store).where(
            AdviceDecision.log_id.in_(query.with_only_columns(QaLog.id)))):
        latest.setdefault(event.log_id, LABEL[event.decision])
    stamp = datetime.now()
    lines = [f"# {store} 门店经营分析报告", "",
             f"生成于 {stamp:%Y-%m-%d %H:%M} · 本次会话共 {len(logs)} 条回复",
             "", "> 演示数据。采纳仅记录店长意向，不代表已下单、调班或通知员工。"]
    for n, log in enumerate(logs, 1):
        data = metadata(log, store)
        lines.extend(["", "---", "", f"## {n}. {log.query.replace(chr(10), ' ')}", "",
                      f"数据截至 {data['data_end']} · 记录 #{log.id}", "", log.answer])
        table = data.get("table")
        if table:
            lines.extend(["", "### 经营指标明细", "", markdown_table(table["columns"], table["rows"])])
        if data.get("advice"):
            advice = data["advice"]
            lines.extend(["", f"**{advice['day']} {advice['kind']}** · {latest.get(log.id, '待处理')}"])
        if data.get("assessment") in ("hit", "miss"):
            lines.extend(["", "问数核对 · " + ("命中" if data["assessment"] == "hit" else
                                              f"未命中（{miss_reason(data)}）")])
        if log.feedback:
            lines.extend(["", "回答评价 · " + ("有帮助" if log.feedback == "up" else "不准确")])
    response = attachment_response("\n".join(lines) + "\n",
        filename=f"{store}_经营分析_{stamp:%Y%m%d_%H%M%S}.md", media_type=MEDIA_MD)
    response.headers["Cache-Control"] = "no-store"
    return response
