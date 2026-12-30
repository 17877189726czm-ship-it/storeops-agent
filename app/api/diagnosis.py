"""异常诊断路由：规则扫描、汇总、记录列表、采纳反馈、推送企业微信、规则维护。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..models import DiagnosisRecord, Store
from ..schemas import AdoptionRequest, DiagnosisRunRequest, RuleUpdateRequest
from ..services import diagnosis as diag_service, followups
from ..services import wecom as wecom_service
from ..services.export import MEDIA_CSV, attachment_response, csv_bytes
from ..services.metrics import get_latest_date, parse_iso_date

router = APIRouter(prefix="/api/diagnosis", tags=["diagnosis"])


@router.get("/followups")
def followup_list(region: str | None = None, store_id: str | None = None,
                  page: int = 1, done: bool = False, db: Session = Depends(get_db)):
    region, store_id = auth.restrict(db, region, store_id)
    return followups.list_items(db, region, store_id, page, done)


@router.post("/followups")
def followup_save(payload: followups.Action, db: Session = Depends(get_db)):
    auth.restrict(db, store_id=payload.store_id)
    return followups.save(db, payload)


@router.post("/run")
def run(payload: DiagnosisRunRequest | None = None, db: Session = Depends(get_db)) -> dict:
    """执行诊断扫描（默认数据截止日、全部门店）。同日同范围重复扫描幂等覆盖。"""
    payload = payload or DiagnosisRunRequest()
    d = parse_iso_date(payload.date) if payload.date else None
    if payload.date and d is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    payload.region, payload.store_id = auth.restrict(db, payload.region, payload.store_id)
    return diag_service.run_diagnosis(db, d, region=payload.region or None, store_id=payload.store_id or None)


@router.get("/summary")
def summary(
    date: str | None = None,
    region: str | None = None,
    store_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """诊断汇总：异常门店数、严重度分布、主因分布、近 7 日趋势、重点异常门店。"""
    region, store_id = auth.restrict(db, region, store_id)
    d = parse_iso_date(date) if date else None
    if date and d is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    return diag_service.get_summary(db, d, region=region or None, store_id=store_id or None)


@router.get("/records")
def records(
    date: str | None = None,
    region: str | None = None,
    store_id: str | None = None,
    severity: str | None = None,
    rule_code: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """诊断记录列表（按严重度与营业额跌幅排序）。"""
    region, store_id = auth.restrict(db, region, store_id)
    d = parse_iso_date(date) if date else None
    if date and d is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    items = diag_service.list_records(
        db, biz_date=d, region=region or None, store_id=store_id or None,
        severity=severity or None, rule_code=rule_code or None, status=status or None, keyword=keyword or None,
    )
    return {"total": len(items), "items": items}


@router.get("/records/export")
def export_records(
    date: str | None = None,
    region: str | None = None,
    store_id: str | None = None,
    severity: str | None = None,
    rule_code: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    """导出诊断记录 CSV（筛选条件与 /records 一致，含证据指标与处置建议）。"""
    region, store_id = auth.restrict(db, region, store_id)
    d = parse_iso_date(date) if date else None
    if date and d is None:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    items = diag_service.list_records(
        db, biz_date=d, region=region or None, store_id=store_id or None,
        severity=severity or None, rule_code=rule_code or None, status=status or None, keyword=keyword or None,
    )
    header = [
        "门店编号", "门店名称", "区域", "城市", "店型", "业务日期", "主因类型", "规则编码", "规则名称",
        "严重度", "状态", "是否采纳", "当日营业额", "营业额变化(%)", "客流变化(%)", "客单价变化(%)",
        "损耗率变化(pp)", "诊断结论", "处置建议",
    ]
    rows: list[list[object]] = [header]
    for it in items:
        chg = it.get("changes") or {}
        target = it.get("target") or {}
        adopted = it.get("adopted")
        rows.append([
            it.get("store_id", ""), it.get("store_name", ""), it.get("region", ""), it.get("city", ""),
            it.get("store_format", ""), it.get("biz_date", ""), it.get("cause_category", ""),
            it.get("rule_code", ""), it.get("rule_name", ""), it.get("severity", ""), it.get("status", ""),
            "已采纳" if adopted is True else ("已忽略" if adopted is False else "未反馈"),
            round(float(target.get("revenue") or 0), 2),
            _num(chg.get("revenue_chg")), _num(chg.get("traffic_chg")), _num(chg.get("ticket_chg")),
            _num(chg.get("waste_rate_diff")), it.get("main_cause", ""), it.get("suggestion", ""),
        ])
    biz_date = d or get_latest_date(db)
    return attachment_response(
        csv_bytes(rows), filename=f"异常诊断_{biz_date.isoformat()}.csv", media_type=MEDIA_CSV
    )


def _num(value: object) -> object:
    """数值保留两位小数；缺失输出空串。"""
    if value is None:
        return ""
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return value


@router.patch("/records/{record_id}")
def adopt(record_id: int, payload: AdoptionRequest, db: Session = Depends(get_db)) -> dict:
    """标记诊断建议是否被采纳（用于统计诊断采纳率、迭代规则）。"""
    if db.info.get("scope"):
        record = db.get(DiagnosisRecord, record_id)
        if not record:
            raise HTTPException(404, "记录不存在")
        auth.restrict(db, store_id=record.store_id)
    result = diag_service.set_adoption(db, record_id, payload.adopted)
    if result is None:
        raise HTTPException(status_code=404, detail="诊断记录不存在")
    return result


@router.post("/records/{record_id}/push")
def push_record(record_id: int, db: Session = Depends(get_db)) -> dict:
    """把异常诊断推送到企业微信（未配置 Webhook 时模拟推送并留痕）。"""
    rec = db.get(DiagnosisRecord, record_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="诊断记录不存在")
    store = db.get(Store, rec.store_id)
    record = diag_service.record_to_dict(rec, store)
    title, content = wecom_service.build_diagnosis_message(store.name if store else rec.store_id, rec.store_id, record)
    message = wecom_service.send_wecom(
        db, msg_type="diagnosis", title=title, content_md=content, store_id=rec.store_id, biz_date=rec.biz_date
    )
    return {"record": record, "message": message}


@router.get("/rules")
def rules(db: Session = Depends(get_db)) -> dict:
    """诊断规则列表（含条件 JSON 与处置建议）。"""
    items = diag_service.list_rules(db)
    return {"total": len(items), "items": items}


@router.put("/rules/{code}")
def update_rule(code: str, payload: RuleUpdateRequest, db: Session = Depends(get_db)) -> dict:
    """更新规则开关 / 阈值条件 / 处置建议（保存后需重新扫描生效）。"""
    try:
        return diag_service.update_rule(
            db, code, enabled=payload.enabled, condition=payload.condition, suggestion=payload.suggestion
        )
    except KeyError:
        raise HTTPException(status_code=404, detail=f"规则不存在：{code}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
