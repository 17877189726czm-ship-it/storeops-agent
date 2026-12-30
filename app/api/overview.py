"""经营总览路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..services import overview as overview_service

router = APIRouter(prefix="/api", tags=["overview"])


@router.get("/live")
def live(region: str | None = None, store_id: str | None = None,
         detail: bool = False, db: Session = Depends(get_db)) -> dict:
    from ..services.live import snapshot
    region, store_id = auth.restrict(db, region, store_id)
    return snapshot(db, region, store_id, detail)


@router.get("/overview")
def overview(
    region: str | None = Query(default=None),
    store_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """经营总览：当日 KPI（对比同星期基线）、近 30 天趋势、区域/城市拆解、异常门店、智能体运行指标。"""
    region, store_id = auth.restrict(db, region, store_id)
    return overview_service.get_overview(db, region=region or None, store_id=store_id or None)
