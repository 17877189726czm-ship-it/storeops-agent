"""经营问数路由。"""
from __future__ import annotations

from .. import monitoring
import json
from hashlib import sha256
from pydantic import BaseModel, Field
from sqlalchemy import select
from ..config import settings
from ..services import square_qa
from ..services.square_ledger import Progress
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..schemas import AskRequest, FeedbackRequest, QAExportRequest
from ..cache import cache
from ..services import dialogue, workflows
from ..services.nlu import parse_filters
from ..services import qa as qa_service
from ..services.export import MEDIA_CSV, MEDIA_MD, attachment_response, csv_bytes, markdown_table

router = APIRouter(prefix="/api/qa", tags=["qa"])


class SquareQuestion(BaseModel):
    use_dify: bool = Field(default=False, strict=True)
    location_id: str = Field(pattern=r"^[a-zA-Z0-9]{1,64}$")
    session_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=300)


def square_locations(request, db):
    user = db.info.get("account")
    if not settings.auth_enabled:
        if not request.client or request.client.host not in ("127.0.0.1", "::1"):
            return []
    elif not user:
        return []
    elif user.role != "admin":
        binding = f"{user.username}:{user.role}:{user.scope_value}"
        allowed = settings.square_qa_grants.get(binding, [])
        return sorted(set(allowed).intersection(db.scalars(select(Progress.location))))
    return list(db.scalars(select(Progress.location).order_by(Progress.location)))


@router.get("/square")
def square_options(request: Request, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return {"locations": square_locations(request, db)}


@router.post("/square")
def square_ask(payload: SquareQuestion, request: Request, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    loc = payload.location_id
    if loc not in square_locations(request, db):
        raise HTTPException(403, "无权访问该 Square 门店或门店尚未同步")
    sid = auth.session_key(db, payload.session_id)
    context = sha256(json.dumps([loc, sid]).encode()).hexdigest()
    try:
        return square_qa.answer(db, loc, payload.query, "qa:square:" + context, use_dify=payload.use_dify)
    except LookupError:
        raise HTTPException(409, "Square 同步数据不完整，请重新同步") from None


def _events(first, steps, sid):
    yield json.dumps(first, ensure_ascii=False) + "\n"
    try:
        result = next(steps)
        while "delta" in result:
            yield json.dumps(result, ensure_ascii=False) + "\n"
            result = next(steps)
        if sid:
            result["session_id"] = sid
        yield json.dumps({"result": jsonable_encoder(result)}, ensure_ascii=False) + "\n"
    except Exception as exc:
        monitoring.error(exc)
        yield json.dumps({"error": "解读未完成，请稍后核对查询结果。"}) + "\n"


@router.post("/ask")
def ask(payload: AskRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    """自然语言问数：返回解读、ECharts 图表配置、明细表、结构化解析、来源与下钻建议。"""
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="问题不能为空")
    try:
        payload, sid = auth.bind_question(db, payload)
        scope = payload.scope
        for store_id in parse_filters(query)["store_ids"]:
            if scope.type == "store" and store_id != scope.value:
                raise HTTPException(403, "店长仅可查询本店")
            auth.restrict(db, store_id=store_id)
        key = f"qa:dialogue:{payload.session_id}" if payload.session_id else None
        previous = cache.get_json(key) if key else None
        if dialogue.standard_dialogue(query) or (previous and dialogue.continuation(query, previous)):
            result = workflows.run(db, payload, standard=True)
            cache.delete("qa:session:" + result["session_id"])
        else:
            if previous:
                cache.delete(key)
            streaming = "application/x-ndjson" in request.headers.get("accept", "")
            steps = qa_service.ask_steps(db, query=query, session_id=payload.session_id, stream=streaming,
                                         role=payload.role, scope=payload.scope.model_dump())
            result = next(steps)
            if "preview" in result:
                if streaming:
                    return StreamingResponse(_events(result, steps, sid), media_type="application/x-ndjson",
                                             headers={"Cache-Control":"no-store", "X-Accel-Buffering":"no"})
                result = next(steps)
        if sid:
            result["session_id"] = sid
        return result
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


@router.post("/sessions/{session_id}/reset")
def reset_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    """清空会话上下文（开始新话题）。"""
    qa_service.reset_session(auth.session_key(db, session_id))
    return {"ok": True, "session_id": session_id}


@router.post("/logs/{log_id}/feedback")
def feedback(log_id: int, payload: FeedbackRequest, db: Session = Depends(get_db)) -> dict:
    """对回答点赞/点踩，用于评估与优化。"""
    if "account" in db.info:
        from ..models import QaLog
        log = db.get(QaLog, log_id)
        if not auth.owns_log(db, log):
            raise HTTPException(404, "问数记录不存在")
    result = qa_service.submit_feedback(db, log_id, payload.feedback)
    if result is None:
        raise HTTPException(status_code=404, detail="问数记录不存在")
    return result


@router.get("/stats")
def stats(db: Session = Depends(get_db)) -> dict:
    """问数运行统计：次数、命中率、满意度、平均耗时。"""
    return qa_service.qa_stats(db)


@router.post("/export")
def export_answer(payload: QAExportRequest) -> Response:
    """把一条问数结果导出为 Markdown 或 CSV 附件（解读 + 结构化表格）。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cols = [c for c in payload.columns if isinstance(c, dict)]
    rows = [r for r in payload.rows if isinstance(r, dict)]
    if payload.format == "csv":
        table_rows: list[list[object]] = []
        if cols:
            table_rows.append([str(c.get("label", c.get("key", ""))) for c in cols])
            for r in rows:
                table_rows.append([r.get(c.get("key", ""), "") for c in cols])
        if not table_rows:
            table_rows = [["问题", "回答"], [payload.query, payload.answer_md]]
        return attachment_response(
            csv_bytes(table_rows), filename=f"问数结果_{stamp}.csv", media_type=MEDIA_CSV
        )

    parts = ["# 问数结果", "", f"> 问题：{payload.query or '（未填写）'}", "", (payload.answer_md or "").strip()]
    table_md = markdown_table(cols, rows) if cols and rows else ""
    if table_md:
        parts.extend(["", "## 数据明细", "", table_md])
    content = "\n".join(parts).rstrip() + "\n"
    return attachment_response(content, filename=f"问数结果_{stamp}.md", media_type=MEDIA_MD)
