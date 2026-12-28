"""Dify 只读网关，开放健康检查、经营问数、单店诊断、排班、库存备货和复盘。"""
from datetime import date, timedelta
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.api.tools import authorize, handler, health
from app.database import get_db
from app.models import DailyMetric, Store
from app.services.multi_task import MultiRequest, run_multi
from app.services.tool_executor import Params, execute, get_latest_date

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.get("/api/tools/health")(health)
app.post("/api/tools/diagnosis")(handler("diagnosis"))
for operation in ("query", "rank", "trend", "compare"):
    path = f"metrics/{operation}"
    app.post("/api/tools/" + path)(handler(path))


@app.post("/api/tools/multi_task")
def multi_task(payload: MultiRequest, scope=Depends(authorize), db=Depends(get_db)):
    try:
        return run_multi(db, payload, scope)
    except PermissionError:
        raise HTTPException(403, "门店不存在或超出授权范围") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: Literal["华东"]
    store_id: str = Field(pattern=r"^(S[0-9]{4})?$")
    period: Literal["daily", "weekly"]
    start_date: date
    end_date: date
    data_end: date


@app.post("/api/tools/review")
def review(payload: ReviewRequest, scope=Depends(authorize), db=Depends(get_db)):
    end = payload.end_date
    daily = payload.period == "daily"
    if payload.data_end != get_latest_date(db) or end > payload.data_end:
        raise HTTPException(422, "请核对复盘日期和数据截止日")
    if (end - payload.start_date).days != (0 if daily else 6):
        raise HTTPException(422, "日报须为单日，周报须为连续七天")
    offsets = (0, 7, 14, 21, 28) if daily else range(14)
    try:
        days = [end - timedelta(days=i) for i in offsets]
    except OverflowError:
        raise HTTPException(422, "无可用基线")
    try:
        p = Params(region=payload.region, store_id=payload.store_id, date=end,
                   start_date=payload.start_date, period=payload.period)
        report = execute(db, "review", p, scope)
    except PermissionError:
        raise HTTPException(403, "门店不存在或超出授权范围") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    stats = report["stats"]
    if (stats["scope_type"], stats["scope_value"]) != (
            "store" if p.store_id else "region", p.store_id or p.region):
        raise HTTPException(403, "复盘范围不匹配")
    # 每店每天只有一行。缺少任一营业日时，不输出基于残缺样本的对比。
    stmt = select(func.count()).select_from(DailyMetric).join(
        Store, Store.id == DailyMetric.store_id).where(Store.region == p.region, DailyMetric.biz_date.in_(days))
    if p.store_id:
        stmt = stmt.where(Store.id == p.store_id)
    if db.scalar(stmt) != len(days) * stats["store_count"]:
        return {"success": False, "code": "incomplete_period"}
    source = "MySQL 演示库" if db.get_bind().dialect.name == "mysql" else "SQLite 演示库"
    report["content_md"] = report["content_md"].replace("POS / 库存系统", source)
    report["content_md"] += "\n\n> 执行统计仅含已保存的记录，未计入对话中临时生成的排班和备货建议。"
    return {"success": True, "data": report}


class ScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store_id: str = Field(pattern=r"^S[0-9]{4}$")
    region: Literal["华东"]
    target_date: date
    data_end: date


@app.post("/api/tools/schedule")
def schedule(payload: ScheduleRequest, scope=Depends(authorize), db=Depends(get_db)):
    latest = get_latest_date(db)
    if payload.data_end != latest:
        raise HTTPException(422, f"请将数据截止日更新为 {latest} 后重试")
    try:
        p = Params(store_id=payload.store_id, region=payload.region, target_date=payload.target_date)
        advice = execute(db, "schedule", p, scope)
    except PermissionError:
        raise HTTPException(403, "门店不存在或超出授权范围") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    keys = ("store_id", "store_name", "biz_date", "weekday", "forecast_orders",
            "forecast_traffic", "max_suggested", "shifts", "holiday_name")
    return {"success": True, "data": {k: advice[k] for k in keys}}


class InventoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store_id: str = Field(pattern=r"^S[0-9]{4}$")
    region: Literal["华东"]
    mode: Literal["stock", "plan"]
    data_end: date
    target_date: date | None = None
    query: str = Field(default="", max_length=300)


@app.post("/api/tools/inventory")
def inventory(payload: InventoryRequest, scope=Depends(authorize), db=Depends(get_db)):
    latest = get_latest_date(db)
    if payload.data_end != latest:
        raise HTTPException(422, f"请将数据截止日更新为 {latest} 后重试")
    if (payload.mode == "plan") != (payload.target_date is not None):
        raise HTTPException(422, "仅备货计划需要目标日期")
    data = payload.model_dump(exclude={"query"})
    try:
        p = Params(store_id=payload.store_id, region=payload.region, date=latest,
                   target_date=payload.target_date)
        # 先校验服务端范围及库存快照，再按目标日预测，避免使用过期库存。
        snapshot = execute(db, "inventory", p, scope)
        if not snapshot["hit"]:
            return {"success": False, "message": snapshot["answer_md"]}
        rows = snapshot["table"]["rows"]
        data["store_name"] = rows[0]["store"]
        if payload.mode == "plan":
            advice = execute(db, "schedule", p, scope)
            data["forecast_orders"] = advice["forecast_orders"]
            rows = advice["purchase"]
        key = "item" if payload.mode == "stock" else "ingredient"
        selected = {r[key] for r in rows if r[key] in payload.query}
        if selected:
            rows = [r for r in rows if r[key] in selected]
        if payload.mode == "stock":
            risks = set()
            if any(word in payload.query for word in ("缺货", "不足", "短缺")):
                risks.add("缺货风险")
            if "积压" in payload.query:
                risks.add("积压风险")
            if risks:
                rows = [r for r in rows if r["risk"] in risks]
        data["rows"] = rows
        return {"success": True, "data": data}
    except PermissionError:
        raise HTTPException(403, "门店不存在或超出授权范围") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
