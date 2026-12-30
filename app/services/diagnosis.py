"""异常诊断服务：规则引擎把“营业额—客流—客单价”异动固化为可配置规则，自动定位下滑门店与主因。"""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..cache import cache
from ..models import DailyMetric, DiagnosisArchive, DiagnosisRecord, DiagnosisRule, Store, StoreFollowup
from .metrics import (
    compute_changes,
    matches_threshold,
    derive_metrics,
    get_baseline_same_weekday,
    get_latest_date,
    get_metrics_for_date,
    get_store_map,
    get_store_scope,
)

SEVERITY_ORDER = {"高": 3, "中": 2, "低": 1}
VALID_OPS = {"<", "<=", ">", ">=", "between"}
ALLOWED_METRICS = {
    "revenue", "orders", "traffic", "avg_ticket", "table_turnover", "conversion_rate", "waste_rate",
    "revenue_chg", "orders_chg", "traffic_chg", "ticket_chg", "turnover_chg", "conversion_chg", "waste_rate_diff",
}


def validate_condition(cond: dict) -> None:
    """校验规则条件 JSON 结构，非法时抛出 ValueError（供规则编辑接口使用）。"""
    if not isinstance(cond, dict) or not isinstance(cond.get("all"), list) or not cond["all"]:
        raise ValueError("条件格式应为 {\"all\": [{metric, op, value}, ...]} 且至少包含一条")
    for item in cond["all"]:
        if not isinstance(item, dict):
            raise ValueError("条件项必须是对象")
        metric, op, value = item.get("metric"), item.get("op"), item.get("value")
        if metric not in ALLOWED_METRICS:
            raise ValueError(f"不支持的指标：{metric}")
        if op not in VALID_OPS:
            raise ValueError(f"不支持的比较符：{op}")
        if op == "between":
            if not (isinstance(value, list) and len(value) == 2 and all(isinstance(v, (int, float)) for v in value)):
                raise ValueError(f"between 需要 [下限, 上限] 数值数组：{metric}")
            if value[0] > value[1]:
                raise ValueError(f"between 下限不能大于上限：{metric}")
        elif not isinstance(value, (int, float)):
            raise ValueError(f"{metric} 的阈值必须是数字")


def eval_condition(cond: dict, values: dict) -> bool:
    """评估条件（all 语义）：所有子条件均满足才命中。"""
    if not cond or not isinstance(cond.get("all"), list):
        return False
    for item in cond["all"]:
        if item.get("metric") not in values:
            return False
        if not matches_threshold(values[item["metric"]], item["op"], item["value"]):
            return False
    return True


def _snapshot_from_row(row: DailyMetric, table_count: int) -> dict:
    return derive_metrics(
        revenue=row.revenue, orders=row.orders, traffic=row.traffic,
        waste_cost=row.waste_cost, table_count=table_count,
    )


def _match_rules(rules: list[DiagnosisRule], target: dict, changes: dict) -> list[dict]:
    """返回命中的规则及最终严重度（高跌幅/高损耗自动升级为高）。"""
    values = {**target, **changes}
    matched: list[dict] = []
    for rule in rules:
        if not rule.enabled:
            continue
        try:
            cond = json.loads(rule.condition_json)
        except json.JSONDecodeError:
            continue
        if not eval_condition(cond, values):
            continue
        severity = rule.severity
        revenue_chg = changes.get("revenue_chg")
        if (revenue_chg is not None and revenue_chg <= -30) or target.get("waste_rate", 0) >= 10:
            severity = "高"
        matched.append(
            {
                "rule_code": rule.code, "rule_name": rule.name, "cause_category": rule.cause_category,
                "severity": severity, "suggestion": rule.suggestion,
                "main_cause": f"{rule.name}：{rule.description.rstrip('。')}",
            }
        )
    matched.sort(key=lambda m: (-SEVERITY_ORDER.get(m["severity"], 0), m["rule_code"]))
    return matched


def evaluate_store(
    db: Session,
    store: Store,
    biz_date: date,
    *,
    baseline_map: dict[str, dict] | None = None,
    target_row: DailyMetric | None = None,
    rules: list[DiagnosisRule] | None = None,
) -> dict:
    """对单店单日执行诊断评估，可被规则扫描与问数“为什么”复用。

    Args:
        db: 数据库会话
        store: 门店
        biz_date: 诊断日期
        baseline_map: 预计算的同星期基线（批量扫描时复用，避免 N+1 查询）
        target_row: 预读取的当日指标行
        rules: 预读取的启用规则列表

    Returns:
        包含 target / baseline / changes / matched / main 的评估结果
    """
    if baseline_map is None:
        baseline_map, baseline_dates = get_baseline_same_weekday(db, biz_date, store_ids=[store.id])
    else:
        # 批量模式下由调用方传入日期列表
        baseline_dates = []
    if target_row is None:
        target_row = db.scalar(
            select(DailyMetric).where(DailyMetric.store_id == store.id, DailyMetric.biz_date == biz_date)
        )
    if rules is None:
        rules = list(db.scalars(select(DiagnosisRule).where(DiagnosisRule.enabled.is_(True))).all())

    if target_row is None:
        return {"store": store, "date": biz_date, "target": None, "baseline": None, "changes": {}, "matched": [], "main": None, "baseline_dates": baseline_dates}

    target = _snapshot_from_row(target_row, store.table_count)
    baseline = baseline_map.get(store.id)
    if (baseline and baseline.get("sample_days", 4) < 4) or not any(
            target[key] for key in ("orders", "traffic", "revenue")) or store.status in ("停业","暂停营业","已停业","闭店","休业"):
        baseline = None
    changes = compute_changes(target, baseline) if baseline else {}
    matched = _match_rules(rules, target, changes) if baseline else []
    return {
        "store": store, "date": biz_date, "target": target, "baseline": baseline,
        "changes": changes, "matched": matched, "main": matched[0] if matched else None,
        "baseline_dates": baseline_dates,
    }


def _invalidate_diag_cache() -> None:
    cache.invalidate_prefix("overview:")
    cache.invalidate_prefix("diag:")
    cache.invalidate_prefix("meta")


def run_diagnosis(
    db: Session,
    biz_date: date | None = None,
    *,
    region: str | None = None,
    store_id: str | None = None,
    allowed_ids: list[str] | None = None,
) -> dict:
    """对指定范围执行诊断扫描并落库（同日同店重复扫描会覆盖旧结果，保证幂等）。"""
    biz_date = biz_date or get_latest_date(db)
    stores = get_store_scope(db, region=region, store_id=store_id)
    if allowed_ids is not None:
        allowed = set(allowed_ids)
        stores = [s for s in stores if s.id in allowed]
    run_id = uuid.uuid4().hex[:12]
    if not stores:
        return {"run_id": run_id, "date": biz_date.isoformat(), "scanned": 0, "records": 0, "flagged_stores": 0, "by_rule": [], "by_severity": {"高": 0, "中": 0, "低": 0}}

    store_ids = [s.id for s in stores]
    store_map = {s.id: s for s in stores}
    target_rows = get_metrics_for_date(db, biz_date, store_ids)
    baseline_map, baseline_dates = get_baseline_same_weekday(db, biz_date, store_ids=store_ids)
    rules = list(db.scalars(select(DiagnosisRule).where(DiagnosisRule.enabled.is_(True))).all())

    # 按门店和规则复用同日记录，保留处理状态与记录 ID
    old_records = db.scalars(
        select(DiagnosisRecord).where(DiagnosisRecord.biz_date == biz_date, DiagnosisRecord.store_id.in_(store_ids))
    ).all()
    executed = set(db.execute(select(StoreFollowup.store_id, StoreFollowup.subject).where(
        StoreFollowup.store_id.in_(store_ids), StoreFollowup.day == biz_date,
        StoreFollowup.kind == "diagnosis")).all())
    remaining = {(r.store_id, r.rule_code): r for r in old_records}

    by_rule: dict[str, dict] = {}
    by_severity = {"高": 0, "中": 0, "低": 0}
    flagged: set[str] = set()
    record_count = 0
    for sid in store_ids:
        store = store_map[sid]
        row = target_rows.get(sid)
        if row is None:
            continue
        result = evaluate_store(db, store, biz_date, baseline_map=baseline_map, target_row=row, rules=rules)
        if not result["matched"]:
            continue
        flagged.add(sid)
        evidence = json.dumps(
            {
                "target": result["target"],
                "baseline": result["baseline"],
                "changes": result["changes"],
                "baseline_dates": [d.isoformat() for d in baseline_dates],
            },
            ensure_ascii=False,
        )
        for m in result["matched"]:
            rec = remaining.pop((sid, m["rule_code"]), None)
            if rec is None:
                rec = DiagnosisRecord(store_id=sid, biz_date=biz_date, rule_code=m["rule_code"])
                db.add(rec)
            if (sid, m["rule_code"]) in executed:
                rec.status = "已执行"
            rec.run_id = run_id
            rec.evidence_json = evidence
            rec.rule_name = m["rule_name"]
            rec.cause_category = m["cause_category"]
            rec.severity = m["severity"]
            rec.main_cause = m["main_cause"]
            rec.suggestion = m["suggestion"]
            record_count += 1
            by_severity[m["severity"]] = by_severity.get(m["severity"], 0) + 1
            slot = by_rule.setdefault(
                m["rule_code"],
                {"rule_code": m["rule_code"], "rule_name": m["rule_name"], "cause_category": m["cause_category"], "severity": m["severity"], "count": 0},
            )
            slot["count"] += 1
    for old in remaining.values():
        if old.adopted is not None:
            db.add(DiagnosisArchive(
                store_id=old.store_id, biz_date=old.biz_date, rule_code=old.rule_code,
                adopted=old.adopted,
                snapshot=json.dumps(record_to_dict(old, store_map[old.store_id]), ensure_ascii=False),
            ))
        db.delete(old)
    db.commit()
    _invalidate_diag_cache()
    return {
        "run_id": run_id,
        "date": biz_date.isoformat(),
        "scanned": len(store_ids),
        "records": record_count,
        "flagged_stores": len(flagged),
        "by_rule": sorted(by_rule.values(), key=lambda x: -x["count"]),
        "by_severity": by_severity,
        "baseline_dates": [d.isoformat() for d in baseline_dates],
    }


def ensure_diagnosis_backfill(db: Session, days: int = 7) -> None:
    """启动时补齐最近 N 天的诊断记录（已扫描过的日期跳过），让趋势图一打开就有数据。"""
    latest = get_latest_date(db)
    for i in range(days):
        d = latest - timedelta(days=i)
        exists = db.scalar(select(DiagnosisRecord.id).where(DiagnosisRecord.biz_date == d).limit(1))
        if not exists:
            run_diagnosis(db, d)


def record_to_dict(rec: DiagnosisRecord, store: Store | None = None) -> dict:
    """诊断记录序列化（含证据）。"""
    evidence: dict = {}
    try:
        evidence = json.loads(rec.evidence_json)
    except json.JSONDecodeError:
        pass
    return {
        "id": rec.id,
        "run_id": rec.run_id,
        "store_id": rec.store_id,
        "store_name": store.name if store else rec.store_id,
        "region": store.region if store else "",
        "city": store.city if store else "",
        "store_format": store.store_format if store else "",
        "biz_date": rec.biz_date.isoformat(),
        "rule_code": rec.rule_code,
        "rule_name": rec.rule_name,
        "cause_category": rec.cause_category,
        "severity": rec.severity,
        "main_cause": rec.main_cause,
        "suggestion": rec.suggestion,
        "status": rec.status,
        "adopted": rec.adopted,
        "created_at": rec.created_at.isoformat(timespec="seconds") if rec.created_at else None,
        "target": evidence.get("target", {}),
        "baseline": evidence.get("baseline", {}),
        "changes": evidence.get("changes", {}),
        "baseline_dates": evidence.get("baseline_dates", []),
    }


def list_records(
    db: Session,
    *,
    biz_date: date | None = None,
    region: str | None = None,
    store_id: str | None = None,
    store_ids: list[str] | None = None,
    severity: str | None = None,
    rule_code: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> list[dict]:
    """按条件查询诊断记录（按严重度、营业额跌幅排序）。store_ids 非空时以门店列表为范围。"""
    biz_date = biz_date or get_latest_date(db)
    if store_ids is not None:
        all_map = get_store_map(db)
        store_map = {sid: all_map[sid] for sid in store_ids if sid in all_map}
    else:
        stores = get_store_scope(db, region=region, store_id=store_id)
        store_map = {s.id: s for s in stores}
    if not store_map:
        return []
    stmt = select(DiagnosisRecord).where(
        DiagnosisRecord.biz_date == biz_date, DiagnosisRecord.store_id.in_(list(store_map.keys()))
    )
    if severity:
        stmt = stmt.where(DiagnosisRecord.severity == severity)
    if rule_code:
        stmt = stmt.where(DiagnosisRecord.rule_code == rule_code)
    if status:
        stmt = stmt.where(DiagnosisRecord.status == status)
    records = list(db.scalars(stmt).all())
    items = [record_to_dict(r, store_map.get(r.store_id)) for r in records]
    if keyword:
        kw = keyword.strip().lower()
        items = [i for i in items if kw in i["store_name"].lower() or kw in i["store_id"].lower() or kw in i["city"].lower() or kw in i["cause_category"].lower()]
    sev_rank = {"高": 3, "中": 2, "低": 1}

    def sort_key(item: dict):
        chg = item.get("changes", {}).get("revenue_chg")
        return (-sev_rank.get(item["severity"], 0), chg if chg is not None else 0)

    items.sort(key=sort_key)
    return items


def get_summary(
    db: Session,
    biz_date: date | None = None,
    *,
    region: str | None = None,
    store_id: str | None = None,
    store_ids: list[str] | None = None,
) -> dict:
    """诊断汇总：异常门店数、严重度分布、主因分布、近 7 日趋势、重点异常门店。"""
    biz_date = biz_date or get_latest_date(db)
    if store_ids is not None:
        return _build_summary(db, biz_date, region, store_id, store_ids)
    key = cache.aggregate_key("diag:", biz_date.isoformat(), region, store_id)
    return cache.remember(key, lambda: _build_summary(db, biz_date, region, store_id, None), 30)


def _build_summary(db, biz_date, region, store_id, store_ids):
    if store_ids is not None:
        all_map = get_store_map(db)
        store_map = {sid: all_map[sid] for sid in store_ids if sid in all_map}
    else:
        stores = get_store_scope(db, region=region, store_id=store_id)
        store_map = {s.id: s for s in stores}
    records = list_records(db, biz_date=biz_date, region=region, store_id=store_id, store_ids=store_ids)
    store_ids = list(store_map.keys())
    stores = list(store_map.values())

    # 每家门店取最严重的一条作为代表记录
    store_main: dict[str, dict] = {}
    for rec in records:
        cur = store_main.get(rec["store_id"])
        if cur is None or SEVERITY_ORDER.get(rec["severity"], 0) > SEVERITY_ORDER.get(cur["severity"], 0):
            store_main[rec["store_id"]] = rec

    by_severity_stores = {"高": 0, "中": 0, "低": 0}
    by_severity_records = {"高": 0, "中": 0, "低": 0}
    for rec in store_main.values():
        by_severity_stores[rec["severity"]] = by_severity_stores.get(rec["severity"], 0) + 1
    for rec in records:
        by_severity_records[rec["severity"]] = by_severity_records.get(rec["severity"], 0) + 1

    by_rule_map: dict[str, dict] = {}
    for rec in records:
        slot = by_rule_map.setdefault(
            rec["rule_code"],
            {"rule_code": rec["rule_code"], "rule_name": rec["rule_name"], "cause_category": rec["cause_category"], "severity": rec["severity"], "count": 0},
        )
        slot["count"] += 1
    by_rule = sorted(by_rule_map.values(), key=lambda x: -x["count"])

    affected_revenue = sum((r.get("target", {}) or {}).get("revenue", 0) for r in store_main.values())

    # 近 7 日异常门店数趋势（按日去重门店数）
    trend: list[dict] = []
    start = biz_date - timedelta(days=6)
    if store_ids:
        rows = db.scalars(
            select(DiagnosisRecord).where(
                DiagnosisRecord.biz_date >= start,
                DiagnosisRecord.biz_date <= biz_date,
                DiagnosisRecord.store_id.in_(store_ids),
            )
        ).all()
        buckets: dict[date, set[str]] = {}
        for r in rows:
            buckets.setdefault(r.biz_date, set()).add(r.store_id)
        for i in range(7):
            d = start + timedelta(days=i)
            trend.append({"date": d.isoformat(), "stores": len(buckets.get(d, set()))})

    top_stores = sorted(
        store_main.values(),
        key=lambda r: (-SEVERITY_ORDER.get(r["severity"], 0), (r.get("changes", {}).get("revenue_chg") if r.get("changes", {}).get("revenue_chg") is not None else 0)),
    )[:8]

    summary = {
        "date": biz_date.isoformat(),
        "scanned_stores": len(stores),
        "flagged_stores": len(store_main),
        "record_count": len(records),
        "by_severity_stores": by_severity_stores,
        "by_severity_records": by_severity_records,
        "by_rule": by_rule,
        "affected_revenue": round(affected_revenue, 2),
        "trend": trend,
        "top_stores": top_stores,
        "pending_records": sum(1 for r in records if r["status"] == "待处理"),
    }
    return summary


def set_adoption(db: Session, record_id: int, adopted: bool) -> dict | None:
    """标记诊断建议是否被店长/运营采纳（采纳率用于迭代评估）。"""
    rec = db.get(DiagnosisRecord, record_id, with_for_update=True)
    if rec is None:
        return None
    if rec.status == "已执行":
        raise HTTPException(409, "已有执行记录，不能改为采纳或忽略")
    rec.adopted = adopted
    rec.status = "已采纳" if adopted else "已忽略"
    db.commit()
    _invalidate_diag_cache()
    store = db.get(Store, rec.store_id)
    return record_to_dict(rec, store)


def list_rules(db: Session) -> list[dict]:
    """规则列表（解析 condition_json）。"""
    rules = list(db.scalars(select(DiagnosisRule).order_by(DiagnosisRule.id)).all())
    return [
        {
            "id": r.id, "code": r.code, "name": r.name, "cause_category": r.cause_category,
            "description": r.description, "condition": json.loads(r.condition_json), "suggestion": r.suggestion,
            "severity": r.severity, "enabled": r.enabled,
            "updated_at": r.updated_at.isoformat(timespec="seconds") if r.updated_at else None,
        }
        for r in rules
    ]


def get_rule_by_code(db: Session, code: str) -> dict | None:
    rule = db.scalar(select(DiagnosisRule).where(DiagnosisRule.code == code))
    if rule is None:
        return None
    return {
        "id": rule.id, "code": rule.code, "name": rule.name, "cause_category": rule.cause_category,
        "description": rule.description, "condition": json.loads(rule.condition_json),
        "suggestion": rule.suggestion, "severity": rule.severity, "enabled": rule.enabled,
        "updated_at": rule.updated_at.isoformat(timespec="seconds") if rule.updated_at else None,
    }


def update_rule(db: Session, code: str, *, enabled: bool | None = None, condition: dict | None = None, suggestion: str | None = None) -> dict:
    """更新规则开关/阈值/建议，按运营反馈持续优化诊断规则。"""
    rule = db.scalar(select(DiagnosisRule).where(DiagnosisRule.code == code))
    if rule is None:
        raise KeyError(code)
    if condition is not None:
        validate_condition(condition)
        rule.condition_json = json.dumps(condition, ensure_ascii=False)
    if suggestion is not None:
        rule.suggestion = suggestion
    if enabled is not None:
        rule.enabled = enabled
    db.commit()
    db.refresh(rule)
    _invalidate_diag_cache()
    return get_rule_by_code(db, code)  # type: ignore[return-value]


def explain_store(db: Session, store: Store, biz_date: date | None = None) -> dict:
    """单店“为什么”解释：优先返回已落库诊断，没有则实时评估（不落库）。"""
    biz_date = biz_date or get_latest_date(db)
    baseline_map, baseline_dates = get_baseline_same_weekday(db, biz_date, store_ids=[store.id])
    result = evaluate_store(db, store, biz_date, baseline_map=baseline_map)
    result["baseline_dates"] = baseline_dates
    return result
