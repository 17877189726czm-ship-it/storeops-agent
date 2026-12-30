"""经营复盘路由。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import ReviewRequest
from ..services import review as review_service
from ..services.export import MEDIA_MD, attachment_response
from ..services.metrics import parse_iso_date

router = APIRouter(prefix="/api/review", tags=["review"])


@router.post("/generate")
def generate(payload: ReviewRequest, db: Session = Depends(get_db)) -> dict:
    """生成经营复盘报告：范围支持集团/区域/门店，周期支持日报/周报。"""
    scope = db.info.get("scope")
    if scope and (payload.scope_type, payload.scope_value) != (scope.type, scope.value):
        raise HTTPException(403, "只能复盘账号授权范围")
    if payload.scope_type in ("region", "store") and not payload.scope_value.strip():
        raise HTTPException(status_code=400, detail="区域/门店复盘需要提供 scope_value")
    end_date = parse_iso_date(payload.end_date) if payload.end_date else None
    if payload.end_date and end_date is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    try:
        return review_service.generate_review(
            db, scope_type=payload.scope_type, scope_value=payload.scope_value.strip(),
            period_type=payload.period_type, end_date=end_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/reports")
def reports(limit: int = Query(default=20, ge=1, le=50), db: Session = Depends(get_db),
            scope_type: Literal["group", "region", "store"] | None = None,
            scope_value: str | None = None, period_type: Literal["daily", "weekly"] | None = None) -> dict:
    """历史复盘报告列表。"""
    items = review_service.list_reports(db, limit=limit, scope_type=scope_type,
                                        scope_value=scope_value, period_type=period_type)
    return {"total": len(items), "items": items}


@router.get("/reports/{report_id}")
def report_detail(report_id: int, db: Session = Depends(get_db)) -> dict:
    data = review_service.get_report(db, report_id)
    if data is None:
        raise HTTPException(status_code=404, detail="复盘报告不存在")
    return data


@router.get("/reports/{report_id}/export")
def export_report(report_id: int, db: Session = Depends(get_db)) -> Response:
    """下载复盘报告 Markdown 原文件（附件）。"""
    data = review_service.get_report(db, report_id)
    if data is None:
        raise HTTPException(status_code=404, detail="复盘报告不存在")
    filename = f"{data['title']}.md"
    return attachment_response(data["content_md"], filename=filename, media_type=MEDIA_MD)
