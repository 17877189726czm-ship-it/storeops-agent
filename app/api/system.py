"""系统与基础数据路由：健康检查、运行模式、门店列表、知识库、企业微信推送记录。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..cache import cache
from ..config import settings
from .. import auth
from ..database import get_db
from ..models import Store, WecomMessage
from ..schemas import Scope
from ..services import knowledge as kb_service
from ..services import llm as llm_service
from ..services.metrics import get_data_start, get_latest_date
from ..services.scheduling import schedule_window
from ..services.wecom import mask_webhook
from ..services.store_notices import target as notice_target

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    """健康检查：数据库连通性 + 数据截止日。"""
    try:
        latest = get_latest_date(db)
        return {"status": "ok", "latest_date": latest.isoformat(), "data_backend": settings.data_backend}
    except Exception:
        # 数据库驱动异常可能包含连接信息和查询参数。
        return {"status": "degraded", "detail": "经营数据暂不可用，请检查数据库连接与数据初始化状态"}


@router.get("/meta")
def meta(db: Session = Depends(get_db)) -> dict:
    """前端启动所需的全局元数据：数据范围、门店列表、运行模式（数据层/缓存/大模型/企业微信）。"""
    latest = get_latest_date(db)
    earliest = get_data_start(db)
    from ..services.metrics import get_store_scope
    region, store = auth.restrict(db)
    stores = get_store_scope(db, region=region, store_id=store)
    if db.info.get("scope") and not stores:
        raise HTTPException(403, "账号没有可用门店")

    # 区域统计
    region_counts: dict[str, int] = {}
    for s in stores:
        region_counts[s.region] = region_counts.get(s.region, 0) + 1
    regions = [{"name": k, "count": v} for k, v in region_counts.items()]

    # 演示用默认视角：优先选一家命中高风险异常的门店作为“店长视角”，否则取第一家
    from ..models import DiagnosisRecord

    demo_store = None
    rec = None if db.info.get("scope") else db.scalar(
        select(DiagnosisRecord).where(DiagnosisRecord.biz_date == latest, DiagnosisRecord.severity == "高").order_by(DiagnosisRecord.id).limit(1)
    )
    if rec:
        demo_store = next((s for s in stores if s.id == rec.store_id), None)
    if demo_store is None and stores:
        demo_store = stores[0]

    llm_status = llm_service.llm_gateway.status()
    wecom_mode = "webhook" if settings.wecom_webhook_url.strip() else "simulate"
    return {
        "app_name": settings.app_name,
        "today": date.today().isoformat(),
        "data_start": earliest.isoformat(),
        "data_end": latest.isoformat(),
        "store_count": len(stores),
        "regions": regions,
        "formats": ["商场店", "街边店", "社区店", "交通枢纽店"],
        "stores": [
            {"id": s.id, "name": s.name, "region": s.region, "city": s.city, "format": s.store_format}
            for s in stores
        ],
        "data_backend": settings.data_backend,
        "cache": {"backend": cache.backend} if db.info.get("scope") else cache.info(),
        "llm": {
            "mode": llm_status["mode"],
            "dify_configured": llm_status["dify_configured"],
            "dify_mode": llm_status["dify_mode"],
            "qwen_configured": llm_status["qwen_configured"],
            "qwen_model": llm_status["qwen_model"],
            "last_error": "" if db.info.get("scope") else llm_status["last_error"],
        },
        "wecom": {
            "mode": wecom_mode,
            "notice_mode": notice_target(store)[0],
            "target": mask_webhook(settings.wecom_webhook_url) if wecom_mode == "webhook" and not db.info.get("scope") else "",
        },
        "schedule_window": schedule_window(db),
        "demo": {
            "manager_store": {"id": demo_store.id, "name": demo_store.name, "region": demo_store.region} if demo_store else None,
            "ops_region": demo_store.region if demo_store else (regions[0]["name"] if regions else ""),
        },
        "role_scopes": {
            "manager": {"type": "store", "value": demo_store.id if demo_store else ""},
            "ops": {"type": "region", "value": demo_store.region if demo_store else ""},
        },
        "scope_hint": Scope().model_dump(),
    }


@router.get("/stores")
def list_stores(
    region: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """门店列表（供下拉选择与筛选）。"""
    stmt = select(Store).order_by(Store.id)
    region, store_id = auth.restrict(db, region)
    if store_id:
        stmt = stmt.where(Store.id == store_id)
    if region:
        stmt = stmt.where(Store.region == region)
    stores = list(db.scalars(stmt).all())
    if keyword:
        kw = keyword.strip().lower()
        stores = [s for s in stores if kw in s.name.lower() or kw in s.id.lower() or kw in s.city.lower()]
    return {
        "total": len(stores),
        "items": [
            {
                "id": s.id, "name": s.name, "region": s.region, "city": s.city, "format": s.store_format,
                "seats": s.seats, "table_count": s.table_count, "staff_quota": s.staff_quota,
                "manager_name": s.manager_name, "opened_year": s.opened_year, "status": s.status,
            }
            for s in stores
        ],
    }


@router.get("/stores/{store_id}")
def store_detail(store_id: str, db: Session = Depends(get_db)) -> dict:
    auth.restrict(db, store_id=store_id)
    store = db.get(Store, store_id)
    if store is None:
        raise HTTPException(status_code=404, detail=f"门店不存在：{store_id}")
    return {
        "id": store.id, "name": store.name, "region": store.region, "city": store.city, "format": store.store_format,
        "seats": store.seats, "table_count": store.table_count, "staff_quota": store.staff_quota,
        "manager_name": store.manager_name, "opened_year": store.opened_year, "status": store.status,
    }


# ---------- 知识库 ----------
@router.get("/knowledge/docs")
def knowledge_docs(
    doc_type: str | None = None,
    q: str | None = None,
    compact: bool = False,
    region: str = "", store_id: str = "",
    db: Session = Depends(get_db),
) -> dict:
    rows = kb_service.catalog(db,_kb_scope(region,store_id))
    docs = kb_service.list_docs(db, doc_type=doc_type, q=q, records=rows)
    by_id = {d.id:d for d in rows}
    for doc in docs:
        entry = by_id[doc["id"]]
        for key in ("version","scope_type","scope_value","audience","starts_at","ends_at","editable","status"):
            doc[key] = getattr(entry,key)
        if compact:
            doc.pop("content", None)
    doc_types = list(dict.fromkeys([*kb_service.DOC_TYPE_ORDER, *(r.doc_type for r in rows)]))
    return {"total": len(docs), "doc_types": doc_types, "items": docs}


def _kb_scope(region,store_id):
    if store_id:
        return {"type":"store","value":store_id}
    if region:
        return {"type":"region","value":region}
    return None


@router.get("/knowledge/search")
def knowledge_search(
    q: str = Query(min_length=1, max_length=200),
    doc_type: str | None = None,
    top_k: int = Query(default=3, ge=1, le=10),
    region: str = "", store_id: str = "",
    db: Session = Depends(get_db),
) -> dict:
    results = kb_service.search_docs(db, q, doc_type=doc_type, top_k=top_k, scope=_kb_scope(region,store_id))
    return {"query": q, "total": len(results), "items": results}


@router.get("/knowledge/docs/{doc_id}")
def knowledge_doc_detail(doc_id: int, region: str = "", store_id: str = "", db: Session = Depends(get_db)) -> dict:
    rows = kb_service.catalog(db,_kb_scope(region,store_id),only=doc_id)
    if not rows:
        raise HTTPException(404, "文档不存在或不在有效范围内")
    return vars(rows[0])


# ---------- 企业微信推送记录 ----------
@router.get("/wecom/messages")
def wecom_messages(limit: int = Query(default=10, ge=1, le=50), db: Session = Depends(get_db)) -> dict:
    msgs = list(db.scalars(select(WecomMessage).order_by(WecomMessage.id.desc()).limit(limit)).all())
    return {
        "items": [
            {
                "id": m.id, "store_id": m.store_id, "biz_date": m.biz_date.isoformat() if m.biz_date else None,
                "msg_type": m.msg_type, "title": m.title, "content": m.content, "status": m.status,
                "target": m.target, "response_text": m.response_text,
                "created_at": m.created_at.isoformat(timespec="seconds") if m.created_at else None,
            }
            for m in msgs
        ]
    }
