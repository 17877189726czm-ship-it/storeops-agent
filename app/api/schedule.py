"""排班与备货路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..schemas import ScheduleRequest
from ..services import scheduling as schedule_service
from ..services.export import MEDIA_CSV, attachment_response, csv_bytes
from ..services.metrics import get_store_scope, parse_iso_date

router = APIRouter(prefix="/api/schedule", tags=["schedule"])


@router.get("/options")
def options(store_id: str | None = None, region: str | None = None, db: Session = Depends(get_db)) -> dict:
    """排班页初始化选项：可选日期范围 + 范围内门店。"""
    window = schedule_service.schedule_window(db)
    region, store_id = auth.restrict(db, region, store_id)
    stores = get_store_scope(db, region=region or None, store_id=store_id or None)
    return {
        "window": window,
        "stores": [
            {"id": s.id, "name": s.name, "region": s.region, "city": s.city, "format": s.store_format, "staff_quota": s.staff_quota}
            for s in stores
        ],
    }


@router.post("/advice")
def create_advice(payload: ScheduleRequest, db: Session = Depends(get_db)) -> dict:
    """生成排班与备货建议（同店同日覆盖旧建议）。"""
    if not payload.store_id.strip():
        raise HTTPException(422, "请指定门店")
    auth.restrict(db, store_id=payload.store_id)
    target = parse_iso_date(payload.date) if payload.date else None
    if payload.date and target is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    try:
        return schedule_service.generate_advice(db, payload.store_id, target)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/advices")
def advices(
    store_id: str | None = None,
    region: str | None = None,
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
) -> dict:
    """历史排班与备货建议列表。"""
    region, store_id = auth.restrict(db, region, store_id)
    items = schedule_service.list_advices(db, store_id=store_id or None, region=region or None, limit=limit)
    return {"total": len(items), "items": items}


@router.get("/advice/{advice_id}")
def advice_detail(advice_id: int, db: Session = Depends(get_db)) -> dict:
    data = schedule_service.get_advice(db, advice_id)
    if data is None:
        raise HTTPException(status_code=404, detail="排班建议不存在")
    auth.restrict(db, store_id=data['store_id'])
    return data


@router.get("/advice/{advice_id}/export")
def export_advice(advice_id: int, db: Session = Depends(get_db)) -> Response:
    """导出排班与备货建议 CSV（含概览、班次表、备货表三段）。"""
    adv = schedule_service.get_advice(db, advice_id)
    if adv is None:
        raise HTTPException(status_code=404, detail="排班建议不存在")
    auth.restrict(db, store_id=adv["store_id"])
    rows: list[list[object]] = [
        ["门店", adv.get("store_name", ""), "门店编号", adv.get("store_id", "")],
        ["业务日期", adv.get("biz_date", ""), "星期", adv.get("weekday", "")],
        ["预测营业额(元)", round(float(adv.get("forecast_revenue") or 0), 2), "预测客流(人)", adv.get("forecast_traffic", "")],
        ["预测订单(单)", adv.get("forecast_orders", ""), "节假日系数", adv.get("holiday_factor", "")],
        ["趋势系数", adv.get("trend_factor", ""), "生成方式", adv.get("model_mode", "")],
        ["已推送企微", "是" if adv.get("pushed") else "否", "推送时间", adv.get("pushed_at") or ""],
        [],
        ["班次", "时段", "当前人数", "建议人数", "缺口", "说明"],
    ]
    for s in adv.get("shifts") or []:
        rows.append([
            s.get("name", ""), s.get("time", ""), s.get("current", ""),
            s.get("suggested", ""), s.get("gap", ""), s.get("note", ""),
        ])
    rows.append([])
    rows.append(["食材/包材", "类别", "现有库存", "单位", "可用天数", "预计消耗", "建议采购", "风险等级", "风险提示"])
    for p in adv.get("purchase") or []:
        rows.append([
            p.get("ingredient", ""), p.get("category", ""), p.get("stock_qty", ""), p.get("unit", ""),
            p.get("stock_days", ""), p.get("forecast_usage", ""), p.get("suggested_purchase", ""),
            p.get("risk_label", ""), p.get("detail", ""),
        ])
    filename = f"排班备货_{adv.get('store_name', adv.get('store_id', ''))}_{adv.get('biz_date', '')}.csv"
    return attachment_response(csv_bytes(rows), filename=filename, media_type=MEDIA_CSV)


@router.post("/advice/{advice_id}/push")
def push_advice(advice_id: int, db: Session = Depends(get_db)) -> dict:
    """推送排班与备货建议到企业微信（未配置 Webhook 时模拟推送并留痕）。"""
    try:
        return schedule_service.push_advice(db, advice_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
