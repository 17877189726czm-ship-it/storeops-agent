"""排班与备货服务：基于历史同星期客流 + 近 7 日趋势 + 节假日系数预测，给出分时人手与采购建议。"""
from __future__ import annotations

import json
import math
from statistics import median
import re
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..cache import cache
from ..models import DailyMetric, InventoryItem, ScheduleAdvice, Store
from ..sync_models import Hourly, Movement
from . import wecom
from .llm import LLMGateway, llm_gateway
from .metrics import (
    fmt_money_exact,
    get_data_start,
    get_holiday,
    get_holiday_factor,
    get_latest_date,
    get_store_scope,
    weekday_cn,
)

# 分时订单占比（10:00–21:59），按店型区分高峰形态；生成时会归一化确保和为 1
HOUR_PROFILES: dict[str, dict[int, float]] = {
    "商场店": {10: 0.05, 11: 0.11, 12: 0.17, 13: 0.13, 14: 0.06, 15: 0.04, 16: 0.04, 17: 0.10, 18: 0.13, 19: 0.10, 20: 0.05, 21: 0.02},
    "街边店": {10: 0.06, 11: 0.12, 12: 0.16, 13: 0.11, 14: 0.05, 15: 0.03, 16: 0.04, 17: 0.10, 18: 0.13, 19: 0.11, 20: 0.06, 21: 0.03},
    "社区店": {10: 0.06, 11: 0.10, 12: 0.14, 13: 0.10, 14: 0.06, 15: 0.05, 16: 0.06, 17: 0.10, 18: 0.14, 19: 0.11, 20: 0.06, 21: 0.02},
    "交通枢纽店": {10: 0.08, 11: 0.12, 12: 0.15, 13: 0.13, 14: 0.08, 15: 0.06, 16: 0.06, 17: 0.10, 18: 0.10, 19: 0.06, 20: 0.04, 21: 0.02},
}
HOURS = list(range(10, 22))
PEAK_AM_HOURS = {11, 12, 13}
PEAK_PM_HOURS = {17, 18, 19}
ORDERS_PER_STAFF_HOUR = 8.5
MIN_STAFF = 2
RISK_ORDER = {"高": 0, "中": 1, "低": 2, "正常": 3}


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _build_template_summary(store: Store, d: date, fc: dict, shifts: list[dict], purchase: list[dict], peaks: list[dict], max_suggested: int, max_current: int) -> str:
    """规则模板生成的排班备货说明（无大模型时使用，保证信息完整可解释）。"""
    gap_shifts = [s for s in shifts if s["gap"] > 0]
    if max_suggested > max_current:
        surplus_total = sum(-s["gap"] for s in shifts if s["gap"] < 0)
        extra = ""
        if surplus_total > 0:
            extra = f"，可先从富余班次调剂 {min(surplus_total, max_suggested - max_current)} 人"
        gap_text = f"峰值人手缺口 **{max_suggested - max_current} 人**{extra}"
    else:
        gap_text = "峰值人手可覆盖需求"
    hol = f"节假日因素：**{fc['holiday_name']}**，客流系数 ×{fc['holiday_factor']:.2f}。" if fc["holiday_name"] else "非节假日。"
    peak_text = "、".join(f"**{p['label']}**（约 {p['orders']:.0f} 单/时）" for p in peaks)
    lines = [
        f"### {store.name}｜{d.month}月{d.day}日（{weekday_cn(d)}）",
        f"**经营预测**：预计营业额 **{fmt_money_exact(fc['forecast_revenue'])}**，订单 **{fc['forecast_orders']} 单**、客流 **{fc['forecast_traffic']} 人**、客单价约 ¥{fc['avg_ticket']:.1f}。{hol}近 7 日趋势系数 ×{fc['trend_factor']:.2f}。",
        f"**高峰与人手**：订单集中在 {peak_text}；建议全店峰值在岗 **{max_suggested} 人**，当前排班峰值 **{max_current} 人**，{gap_text}。",
        "**排班建议**："
        + "；".join(
            f"{s['name']}建议 {s['suggested']} 人（当前 {s['current']} 人，{'缺 ' + str(s['gap']) + ' 人' if s['gap'] > 0 else ('富余 ' + str(-s['gap']) + ' 人' if s['gap'] < 0 else '持平')}）"
            for s in shifts
        )
        + "。",
    ]
    buys = [p for p in purchase if p["suggested_purchase"] > 0]
    if buys:
        lines.append("**备货建议**：" + "；".join(f"{p['ingredient']} 建议采购 {p['suggested_purchase']:g}{p['unit']}（可用 {p['stock_days']:.1f} 天）" for p in buys) + "。")
    else:
        lines.append("**备货建议**：现有库存可覆盖预测消耗，无需追加采购。")
    risks = [p for p in purchase if p["risk_level"] in ("高", "中")]
    if risks:
        lines.append("**风险提醒**：" + "；".join(f"{p['ingredient']}（{p['risk_label']}）" for p in risks) + "。")
    lines.append("**说明**：以上由智能体基于近 28 天同星期客流、近 7 日趋势与节假日系数生成，请店长结合门店实际确认后执行。")
    return "\n\n".join(lines)


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)


def _clean_llm_summary(text: str) -> str:
    """清洗大模型排班说明：去代码围栏；若模型仍输出 JSON/键值对等结构化内容则判为无效（调用方回退模板）。"""
    cleaned = _FENCE_RE.sub("", (text or "").strip()).strip()
    cleaned = cleaned.replace("```", "").strip()
    if not cleaned or cleaned[0] in "{[}]\"" or cleaned.count('":') >= 2:
        return ""
    return cleaned[:800]


def compute_advice(
    db: Session,
    store: Store,
    target_date: date,
    *,
    gateway: LLMGateway | None = None,
    use_llm: bool = True,
) -> dict:
    """计算指定门店指定日期的客流预测、分时人手、班次与备货建议（不落库）。

    Args:
        db: 数据库会话
        store: 门店
        target_date: 预测目标日期
        gateway: 大模型网关（默认全局单例）
        use_llm: 是否允许调用大模型润色说明

    Returns:
        排班备货建议字典
    """
    gateway = gateway or llm_gateway
    latest = get_latest_date(db)
    if not 1 <= (target_date - latest).days <= 21:
        raise ValueError(f"排班日期须在 {latest + timedelta(days=1)} 至 {latest + timedelta(days=21)} 之间")
    # 预测只用完整营业日，避免未闭店时低估明日需求。
    latest = min(latest, date.today() - timedelta(days=1))
    history_start = latest - timedelta(days=27)
    rows = list(
        db.scalars(
            select(DailyMetric)
            .where(DailyMetric.store_id == store.id, DailyMetric.biz_date >= history_start, DailyMetric.biz_date <= latest)
            .order_by(DailyMetric.biz_date)
        ).all()
    )
    if not rows:
        raise ValueError(f"门店 {store.id} 缺少历史经营数据，无法生成排班建议")
    if store.status in ("停业","暂停营业","已停业","闭店","休业"):
        raise ValueError("门店处于停业状态，请先确认营业日期。")
    if rows[-1].biz_date != latest or not any(r.traffic or r.orders for r in rows):
        raise ValueError("最近完整营业日缺少销售记录或历史客流与订单全为零，请先核对 POS 数据。")

    # 1) 同星期客流基准（取最近 4 个同星期几）
    same_weekday = [r for r in rows if r.biz_date.weekday() == target_date.weekday()][-4:]
    basis = same_weekday or rows[-7:]
    # 对齐普通营业日，避免历史节假日被重复放大。中位数降低单日异常的影响。
    base_traffic = median(r.traffic / get_holiday_factor(r.biz_date)[0] for r in basis)
    total_orders = sum(r.orders for r in rows) or 1
    total_traffic = sum(r.traffic for r in rows) or 1
    total_revenue = sum(r.revenue for r in rows)
    avg_conversion = total_orders / total_traffic
    avg_ticket = total_revenue / total_orders

    # 2) 近 7 日趋势系数（相对前 7 日，限幅后按 20% 加权，避免异常日放大波动）
    recent = rows[-7:]
    prev = rows[-14:-7] if len(rows) >= 14 else []
    trend_factor = 1.0
    if prev:
        recent_avg = _mean([float(r.orders) for r in recent])
        prev_avg = _mean([float(r.orders) for r in prev]) or 1.0
        # 单周变化只作为弱信号，限制偶发大单和停业日对预测的影响。
        trend_factor = 1 + 0.2 * (min(1.15, max(0.85, recent_avg / prev_avg)) - 1)

    # 3) 节假日系数
    holiday_factor, holiday_name = get_holiday_factor(target_date)
    forecast_traffic = max(1, round(base_traffic * trend_factor * holiday_factor))
    forecast_orders = max(1, round(forecast_traffic * avg_conversion))
    forecast_revenue = round(forecast_orders * avg_ticket, 2)

    # 4) 分时订单与人手需求
    profile = HOUR_PROFILES.get(store.store_format, HOUR_PROFILES["街边店"])
    measured = dict(db.execute(select(Hourly.hour,func.sum(Hourly.traffic)).where(
        Hourly.store_id == store.id, Hourly.biz_date.in_([r.biz_date for r in basis])
    ).group_by(Hourly.hour)).all())
    if all(h in measured for h in HOURS) and sum(measured.values()) > 0:
        profile = {h:measured[h] for h in HOURS}
    share_sum = sum(profile.values()) or 1.0
    shares = {h: profile[h] / share_sum for h in HOURS}

    quota = store.staff_quota
    # 四舍五入（half-up）拆分现有排班：早班 40% / 晚班 45% / 高峰支援 剩余部分
    current_early = max(MIN_STAFF, int(quota * 0.40 + 0.5))
    current_late = max(MIN_STAFF, int(quota * 0.45 + 0.5))
    current_peak = max(0, quota - current_early - current_late)

    def current_staff(h: int) -> int:
        if h < 15:
            return current_early + (current_peak if h in PEAK_AM_HOURS else 0)
        return current_late + (current_peak if h in PEAK_PM_HOURS else 0)

    need = {
        h: max(MIN_STAFF, math.ceil(forecast_orders * shares[h] / ORDERS_PER_STAFF_HOUR))
        for h in HOURS
    }

    # 5) 求解三班次建议人数：早班(10–15) / 晚班(15–22) / 高峰支援(11–14、17–20)
    early = max(need[10], need[14], MIN_STAFF)
    late = max(need[15], need[16], need[20], need[21], MIN_STAFF)
    peak_need = max(
        0,
        max([need[h] - early for h in PEAK_AM_HOURS] + [need[h] - late for h in PEAK_PM_HOURS] + [0]),
    )

    def suggested_staff(h: int) -> int:
        if h < 15:
            return early + (peak_need if h in PEAK_AM_HOURS else 0)
        return late + (peak_need if h in PEAK_PM_HOURS else 0)

    hourly: list[dict] = []
    for h in HOURS:
        orders_h = forecast_orders * shares[h]
        hourly.append(
            {
                "hour": h,
                "label": f"{h}:00",
                "orders": round(orders_h, 1),
                "traffic": round(forecast_traffic * shares[h]),
                "need": need[h],
                "current_staff": current_staff(h),
                "suggested_staff": suggested_staff(h),
            }
        )

    def gap_note(gap: int) -> str:
        if gap > 0:
            return f"需增派 {gap} 人"
        if gap < 0:
            return f"富余 {-gap} 人，可支援邻店或安排培训"
        return "与人手需求持平"

    shift_specs = [
        ("早班", "10:00–15:00", current_early, early),
        ("晚班", "15:00–22:00", current_late, late),
        ("高峰支援", "11:00–14:00 / 17:00–20:00", current_peak, peak_need),
    ]
    surplus_total = sum(max(0, cur - sug) for _, _, cur, sug in shift_specs)
    shifts = [
        {
            "name": name, "time": span, "current": cur, "suggested": sug, "gap": sug - cur,
            "note": gap_note(sug - cur) + ("（可由富余班次调剂）" if (sug - cur) > 0 and surplus_total > 0 else ""),
        }
        for name, span, cur, sug in shift_specs
    ]

    top_hours = sorted(HOURS, key=lambda h: forecast_orders * shares[h], reverse=True)[:2]
    top_hours.sort()
    peaks = [
        {
            "hour": h,
            "label": f"{h}:00–{h + 1}:00",
            "orders": round(forecast_orders * shares[h], 1),
            "need": need[h],
            "current_staff": current_staff(h),
            "suggested_staff": suggested_staff(h),
            "gap": need[h] - current_staff(h),
        }
        for h in top_hours
    ]
    max_suggested = max(suggested_staff(h) for h in HOURS)
    max_current = max(current_staff(h) for h in HOURS)

    # 6) 备货建议
    inventory = list(
        db.scalars(select(InventoryItem).where(InventoryItem.store_id == store.id).order_by(InventoryItem.id)).all()
    )
    if not inventory:
        raise ValueError("缺少库存快照，请先同步库存后再生成备货建议。")
    if any(item.updated_date is None or item.updated_date < latest for item in inventory):
        raise ValueError("库存快照早于最近完整营业日，请先同步库存后再生成排班备货建议。")
    # 同星期四次完整出库与报损的上界，避免低估易耗品。仅使用预测日前的记录。
    reserve = dict(db.execute(select(Movement.ingredient,func.max(Movement.outbound + Movement.waste))
        .where(Movement.store_id == store.id, Movement.biz_date.in_([r.biz_date for r in same_weekday]))
        .group_by(Movement.ingredient).having(func.count()==4)).all())
    purchase: list[dict] = []
    for item in inventory:
        forecast_usage = round(forecast_orders * item.usage_per_order, 3)
        stock_days = round(item.stock_qty / forecast_usage, 2) if forecast_usage > 0 else 0.0
        target_stock = forecast_usage * item.target_coverage_days
        safety = min(reserve.get(item.ingredient,0), forecast_usage * item.shelf_life_days)
        target_stock = max(target_stock,safety)
        deficit = target_stock - item.stock_qty
        step = 10.0 if item.unit == "个" else 0.5
        suggested_purchase = 0.0
        if deficit > 0:
            suggested_purchase = round(math.ceil(deficit / step) * step, 1)
        if item.unit == "个":
            suggested_purchase = float(int(suggested_purchase))

        if stock_days < 0.8:
            level, label = "高", "缺货风险"
            detail = f"库存仅可支撑 {stock_days:.1f} 天，低于 0.8 天安全线，建议立即补货 {suggested_purchase:g}{item.unit}"
        elif item.stock_qty > forecast_usage * item.shelf_life_days:
            level, label = "中", "积压/损耗风险"
            suggested_purchase = 0.0
            detail = f"可用 {stock_days:.1f} 天，已超过保质期 {item.shelf_life_days} 天，建议停止订货并优先消化"
        elif item.stock_qty < safety and safety > forecast_usage * item.target_coverage_days:
            level, label = "低", "建议补货"
            detail = f"历史同星期出库与报损较高，建议补货 {suggested_purchase:g}{item.unit}"
        elif item.stock_qty < target_stock:
            level, label = "低", "建议补货"
            detail = f"可用 {stock_days:.1f} 天，低于目标覆盖 {item.target_coverage_days:g} 天，建议补货 {suggested_purchase:g}{item.unit}"
        else:
            level, label = "正常", "库存充足"
            detail = f"可用 {stock_days:.1f} 天，可覆盖预测消耗"
        purchase.append(
            {
                "ingredient": item.ingredient,
                "category": item.category,
                "unit": item.unit,
                "stock_qty": item.stock_qty,
                "stock_days": stock_days,
                "forecast_usage": forecast_usage,
                "target_coverage_days": item.target_coverage_days,
                "shelf_life_days": item.shelf_life_days,
                "suggested_purchase": suggested_purchase,
                "risk_level": level,
                "risk_label": label,
                "detail": detail,
            }
        )
    purchase.sort(key=lambda p: (RISK_ORDER[p["risk_level"]], p["stock_days"]))

    fc = {
        "forecast_traffic": forecast_traffic,
        "forecast_orders": forecast_orders,
        "forecast_revenue": forecast_revenue,
        "avg_ticket": round(avg_ticket, 2),
        "trend_factor": round(trend_factor, 3),
        "holiday_factor": round(holiday_factor, 2),
        "holiday_name": holiday_name,
    }
    summary = _build_template_summary(store, target_date, fc, shifts, purchase, peaks, max_suggested, max_current)
    model_mode = "rule"

    # 7) 可选：大模型基于结构化事实润色说明（错峰失败不影响规则结果）
    if use_llm:
        facts = {
            "store": store.name, "date": target_date.isoformat(), "weekday": weekday_cn(target_date),
            "forecast": fc, "peaks": peaks,
            "max_suggested_staff": max_suggested, "max_current_staff": max_current,
            "shifts": shifts,
            "purchase_top": [p for p in purchase if p["suggested_purchase"] > 0][:5],
            "risks": [{"ingredient": p["ingredient"], "risk": p["risk_label"], "detail": p["detail"]} for p in purchase if p["risk_level"] in ("高", "中")],
        }
        system = (
            "你是连锁餐饮集团的门店经营助手。请仅依据给定的结构化事实，用简洁中文输出一段排班与备货说明，"
            "必须保留关键数字（预测营业额、客流、订单、高峰时段、各班次建议人数与缺口、重点补货食材与风险），"
            "不得编造任何未提供的数字或事实。直接输出面向店长的说明文字：先一句话结论，再用「排班」「备货」两个小标题和短列表展开，"
            "不超过 260 字；禁止输出 JSON、代码块、键值对或对输入数据的复述。"
        )
        user = "请基于以下事实生成门店排班与备货说明：\n" + json.dumps(facts, ensure_ascii=False)
        result = gateway.generate_text("schedule_summary", system, user, context=json.dumps(facts, ensure_ascii=False))
        insight = _clean_llm_summary(result.text) if result and result.text else ""
        if insight:
            summary = insight
            model_mode = result.provider

    shifts_with_gap = [s for s in shifts if s["gap"] > 0]
    return {
        "store_id": store.id,
        "store_name": store.name,
        "region": store.region,
        "store_format": store.store_format,
        "biz_date": target_date.isoformat(),
        "weekday": weekday_cn(target_date),
        "forecast_traffic": forecast_traffic,
        "forecast_orders": forecast_orders,
        "forecast_revenue": forecast_revenue,
        "avg_ticket": round(avg_ticket, 2),
        "holiday_factor": round(holiday_factor, 2),
        "holiday_name": holiday_name,
        "trend_factor": round(trend_factor, 3),
        "hourly": hourly,
        "shifts": shifts,
        "peaks": peaks,
        "max_suggested": max_suggested,
        "max_current": max_current,
        "gap_shifts": shifts_with_gap,
        "purchase": purchase,
        "risks": [p for p in purchase if p["risk_level"] in ("高", "中")],
        "summary": summary,
        "model_mode": model_mode,
    }


def advice_to_dict(advice: ScheduleAdvice, store: Store | None = None) -> dict:
    """持久化记录转字典。"""
    d = advice.biz_date
    hol = get_holiday(d)
    hourly = json.loads(advice.hourly_json)
    return {
        "id": advice.id,
        "store_id": advice.store_id,
        "store_name": store.name if store else advice.store_id,
        "region": store.region if store else "",
        "store_format": store.store_format if store else "",
        "biz_date": d.isoformat(),
        "weekday": weekday_cn(d),
        "forecast_traffic": advice.forecast_traffic,
        "forecast_orders": advice.forecast_orders,
        "forecast_revenue": advice.forecast_revenue,
        "holiday_factor": advice.holiday_factor,
        "holiday_name": hol[0] if hol else None,
        "trend_factor": advice.trend_factor,
        "hourly": hourly,
        "shifts": json.loads(advice.shifts_json),
        "purchase": json.loads(advice.purchase_json),
        "risks": json.loads(advice.risks_json),
        "summary": advice.summary,
        "model_mode": advice.model_mode,
        "pushed": advice.pushed,
        "pushed_at": advice.pushed_at.isoformat(timespec="seconds") if advice.pushed_at else None,
        "created_at": advice.created_at.isoformat(timespec="seconds") if advice.created_at else None,
    }


def generate_advice(
    db: Session,
    store_id: str,
    target_date: date | None = None,
    *,
    persist: bool = True,
    use_llm: bool = True,
    gateway: LLMGateway | None = None,
) -> dict:
    """生成排班与备货建议并（可选）落库；同店同日重新生成会覆盖旧建议。"""
    store = db.get(Store, store_id)
    if store is None:
        raise KeyError(f"门店不存在：{store_id}")
    latest = get_latest_date(db)
    target_date = target_date or (latest + timedelta(days=1))
    data = compute_advice(db, store, target_date, gateway=gateway, use_llm=use_llm)
    if not persist:
        data["id"] = None
        data["pushed"] = False
        data["pushed_at"] = None
        data["risks"] = data["risks"]
        return data

    existing = list(
        db.scalars(select(ScheduleAdvice).where(ScheduleAdvice.store_id == store_id, ScheduleAdvice.biz_date == target_date)).all()
    )
    for old in existing:
        db.delete(old)
    db.flush()

    advice = ScheduleAdvice(
        store_id=store_id,
        biz_date=target_date,
        forecast_traffic=data["forecast_traffic"],
        forecast_orders=data["forecast_orders"],
        forecast_revenue=data["forecast_revenue"],
        holiday_factor=data["holiday_factor"],
        trend_factor=data["trend_factor"],
        hourly_json=json.dumps(data["hourly"], ensure_ascii=False),
        shifts_json=json.dumps(data["shifts"], ensure_ascii=False),
        purchase_json=json.dumps(data["purchase"], ensure_ascii=False),
        risks_json=json.dumps(data["risks"], ensure_ascii=False),
        summary=data["summary"],
        model_mode=data["model_mode"],
        pushed=False,
        created_at=datetime.now(),
    )
    db.add(advice)
    db.commit()
    db.refresh(advice)
    cache.invalidate_prefix("overview:")
    result = advice_to_dict(advice, store)
    result["peaks"] = data["peaks"]
    result["max_suggested"] = data["max_suggested"]
    result["max_current"] = data["max_current"]
    result["gap_shifts"] = data["gap_shifts"]
    return result


def list_advices(db: Session, *, store_id: str | None = None, region: str | None = None, limit: int = 10) -> list[dict]:
    """历史排班建议（按创建时间倒序）。"""
    stores = get_store_scope(db, region=region, store_id=store_id)
    store_map = {s.id: s for s in stores}
    if not store_map:
        return []
    rows = list(
        db.scalars(
            select(ScheduleAdvice)
            .where(ScheduleAdvice.store_id.in_(list(store_map.keys())))
            .order_by(ScheduleAdvice.created_at.desc(), ScheduleAdvice.id.desc())
            .limit(limit)
        ).all()
    )
    items = []
    for advice in rows:
        d = advice_to_dict(advice, store_map.get(advice.store_id))
        item = {
            "id": d["id"], "store_id": d["store_id"], "store_name": d["store_name"], "biz_date": d["biz_date"],
            "forecast_revenue": d["forecast_revenue"], "forecast_orders": d["forecast_orders"],
            "model_mode": d["model_mode"], "pushed": d["pushed"], "pushed_at": d["pushed_at"],
            "created_at": d["created_at"], "risks": [r["ingredient"] + "·" + r["risk_label"] for r in d["risks"]],
            "has_gap": any(s["gap"] > 0 for s in d["shifts"]),
        }
        items.append(item)
    return items


def get_advice(db: Session, advice_id: int) -> dict | None:
    advice = db.get(ScheduleAdvice, advice_id)
    if advice is None:
        return None
    store = db.get(Store, advice.store_id)
    return advice_to_dict(advice, store)


def push_advice(db: Session, advice_id: int) -> dict:
    """把排班与备货建议推送到企业微信（或模拟），并更新推送状态。"""
    advice = db.get(ScheduleAdvice, advice_id)
    if advice is None:
        raise KeyError(f"排班建议不存在：{advice_id}")
    store = db.get(Store, advice.store_id)
    data = advice_to_dict(advice, store)
    title, content = wecom.build_schedule_message(store.name if store else advice.store_id, data)
    message = wecom.send_wecom(
        db, msg_type="schedule", title=title, content_md=content,
        store_id=advice.store_id, biz_date=advice.biz_date,
    )
    # 仅记录最近一次真实成功，失败重试不能覆盖已有成功时间。
    if message["status"] == "已推送":
        advice.pushed = True
        advice.pushed_at = datetime.now()
    db.commit()
    db.refresh(advice)
    cache.invalidate_prefix("overview:")
    return {"advice": advice_to_dict(advice, store), "message": message}


def schedule_window(db: Session) -> dict:
    """排班日期选择范围：数据截止日后的 21 天（覆盖元旦等节假日系数）。"""
    latest = get_latest_date(db)
    start = get_data_start(db)
    return {
        "history_start": start.isoformat(),
        "latest_date": latest.isoformat(),
        "min_date": (latest + timedelta(days=1)).isoformat(),
        "max_date": (latest + timedelta(days=21)).isoformat(),
        "default_date": (latest + timedelta(days=1)).isoformat(),
    }
