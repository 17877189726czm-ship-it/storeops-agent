"""共享指标层：日期/节假日、指标派生、同星期基线、聚合与格式化。

所有业务模块（问数、诊断、排班、复盘、总览）共用这一套口径，保证“经营口径统一、数据可追溯”。
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DailyMetric, Store
from ..sync_models import Hourly

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 节假日及客流系数（演示用；生产环境应接入节假日日历服务）
_HOLIDAY_RANGES: list[tuple[str, date, date, float]] = [
    ("元旦", date(2025, 1, 1), date(2025, 1, 3), 1.20),
    ("春节", date(2025, 1, 28), date(2025, 2, 4), 0.72),
    ("劳动节", date(2025, 5, 1), date(2025, 5, 5), 1.22),
    ("国庆节", date(2025, 10, 1), date(2025, 10, 7), 1.30),
    ("元旦", date(2026, 1, 1), date(2026, 1, 3), 1.20),
    ("春节", date(2026, 2, 16), date(2026, 2, 22), 0.72),
    ("清明节", date(2026, 4, 4), date(2026, 4, 6), 1.08),
    ("劳动节", date(2026, 5, 1), date(2026, 5, 5), 1.22),
    ("端午节", date(2026, 6, 19), date(2026, 6, 21), 1.08),
    ("中秋节", date(2026, 9, 25), date(2026, 9, 27), 1.15),
    ("国庆节", date(2026, 10, 1), date(2026, 10, 7), 1.28),
    ("元旦", date(2027, 1, 1), date(2027, 1, 3), 1.20),
    ("春节", date(2027, 2, 5), date(2027, 2, 12), 0.72),
]
_HOLIDAY_MAP: dict[date, tuple[str, float]] = {}
for _name, _start, _end, _factor in _HOLIDAY_RANGES:
    _d = _start
    while _d <= _end:
        _HOLIDAY_MAP[_d] = (_name, _factor)
        _d += timedelta(days=1)


def weekday_cn(d: date) -> str:
    """返回中文星期（周一…周日）。"""
    return WEEKDAY_CN[d.weekday()]


def get_holiday(d: date) -> tuple[str, float] | None:
    """返回 (节假日名称, 客流系数)；非节假日返回 None。"""
    return _HOLIDAY_MAP.get(d)


def get_holiday_factor(d: date) -> tuple[float, str | None]:
    """返回 (节假日系数, 名称)。"""
    item = get_holiday(d)
    if item is None:
        return 1.0, None
    return item[1], item[0]


def parse_iso_date(value: str | date | None) -> date | None:
    """把 'YYYY-MM-DD' 或 date 转成 date；非法输入返回 None。"""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """安全除法，分母为 0 时返回默认值。"""
    if denominator in (0, None):
        return default
    return numerator / denominator


def pct_change(current: float | None, base: float | None) -> float | None:
    """变化率（百分数，保留 2 位）；基准缺失或为 0 时返回 None。"""
    if current is None or base in (None, 0):
        return None
    return round((current - base) / base * 100, 2)


def derive_metrics(
    *,
    revenue: float,
    orders: int,
    traffic: int,
    waste_cost: float,
    table_count: int,
) -> dict:
    """由基础量派生出统一口径的指标快照。"""
    return {
        "revenue": round(float(revenue), 2),
        "orders": int(orders),
        "traffic": int(traffic),
        "avg_ticket": round(safe_div(revenue, orders), 2),
        "table_turnover": round(safe_div(orders, table_count), 2),
        "conversion_rate": round(safe_div(orders, traffic) * 100, 2),
        "waste_rate": round(safe_div(waste_cost, revenue) * 100, 2),
        "waste_cost": round(float(waste_cost), 2),
        "table_count": int(table_count),
    }


def aggregate_snapshots(snapshots: list[dict]) -> dict:
    """把多门店快照聚合成范围快照（加权口径，避免简单平均失真）。"""
    revenue = sum(s["revenue"] for s in snapshots)
    orders = sum(s["orders"] for s in snapshots)
    traffic = sum(s["traffic"] for s in snapshots)
    waste_cost = sum(s["waste_cost"] for s in snapshots)
    table_count = sum(s.get("table_count", 0) for s in snapshots)
    return derive_metrics(
        revenue=revenue,
        orders=orders,
        traffic=traffic,
        waste_cost=waste_cost,
        table_count=table_count,
    )


CHANGE_FIELD_MAP: dict[str, str] = {
    "revenue_chg": "revenue",
    "orders_chg": "orders",
    "traffic_chg": "traffic",
    "ticket_chg": "avg_ticket",
    "avg_ticket_chg": "avg_ticket",
    "turnover_chg": "table_turnover",
    "table_turnover_chg": "table_turnover",
    "conversion_chg": "conversion_rate",
}


def matches_threshold(value: float | None, op: str, threshold) -> bool:
    """排名筛选和诊断规则共用。缺失值不命中，区间包含两个端点。"""
    if value is None:
        return False
    if op == "<":
        return value < threshold
    if op == "<=":
        return value <= threshold
    if op == ">":
        return value > threshold
    if op == ">=":
        return value >= threshold
    if op == "between":
        return threshold[0] <= value <= threshold[1]
    return False


def compute_changes(target: dict, baseline: dict | None) -> dict:
    """计算目标快照相对基线的变化：除损耗率用百分点外，其余为百分比。"""
    changes: dict[str, float | None] = {}
    for chg_key, field in CHANGE_FIELD_MAP.items():
        changes[chg_key] = pct_change(target.get(field), (baseline or {}).get(field))
    if baseline and "waste_rate" in baseline:
        changes["waste_rate_diff"] = round(target.get("waste_rate", 0) - baseline.get("waste_rate", 0), 2)
    else:
        changes["waste_rate_diff"] = None
    return changes


def get_latest_date(db: Session) -> date:
    """数据中最新营业日期。"""
    value = db.scalar(select(func.max(DailyMetric.biz_date)))
    if value is None:
        raise RuntimeError("经营数据为空：请先执行数据初始化（AUTO_SEED=true 或调用 seed）")
    return value


def get_data_start(db: Session) -> date:
    """数据中最早营业日期。"""
    value = db.scalar(select(func.min(DailyMetric.biz_date)))
    if value is None:
        raise RuntimeError("经营数据为空")
    return value


def get_store_map(db: Session) -> dict[str, Store]:
    """门店 ID -> Store 映射。"""
    return {s.id: s for s in db.scalars(select(Store)).all()}


def get_store_scope(db: Session, *, region: str | None = None, store_id: str | None = None) -> list[Store]:
    """按区域/门店限定门店范围（角色数据权限在 API 层转换为这两个参数）。"""
    stmt = select(Store)
    if store_id:
        stmt = stmt.where(Store.id == store_id)
    if region:
        stmt = stmt.where(Store.region == region)
    return list(db.scalars(stmt.order_by(Store.id)).all())


def get_metrics_for_date(
    db: Session,
    target_date: date,
    store_ids: list[str] | None = None,
) -> dict[str, DailyMetric]:
    """读取某日各门店经营记录。"""
    stmt = select(DailyMetric).where(DailyMetric.biz_date == target_date)
    if store_ids is not None:
        if not store_ids:
            return {}
        stmt = stmt.where(DailyMetric.store_id.in_(store_ids))
    return {row.store_id: row for row in db.scalars(stmt).all()}


def get_baseline_same_weekday(
    db: Session,
    target_date: date,
    lookback_weeks: int = 4,
    store_ids: list[str] | None = None,
    *,
    store_map: dict[str, Store] | None = None,
) -> tuple[dict[str, dict], list[date]]:
    """计算目标日期的同星期基线（前 N 个同星期几的日均值）。

    Returns:
        (store_id -> 基线快照, 实际用到的基线日期列表)
    """
    if store_map is None:
        store_map = get_store_map(db)
    base_dates = [target_date - timedelta(weeks=i) for i in range(1, lookback_weeks + 1)]
    stmt = (
        select(DailyMetric.store_id, DailyMetric.biz_date, DailyMetric.revenue, DailyMetric.orders,
               DailyMetric.traffic, DailyMetric.waste_cost)
        .where(DailyMetric.biz_date.in_(base_dates))
    )
    if store_ids is not None:
        if not store_ids:
            return {}, []
        stmt = stmt.where(DailyMetric.store_id.in_(store_ids))
    rows = db.execute(stmt).all()
    if not rows:
        return {}, []

    # 当日未闭店时，按门店最近一次 POS 快照比较历史相同时段。
    partial = {}
    if target_date == date.today():
        cutoffs = {sid:r.updated_at for sid,r in get_metrics_for_date(db,target_date,store_ids).items()
                   if r.source == "HTTP" and r.updated_at.hour < 22}
        if cutoffs:
            for h in db.scalars(select(Hourly).where(Hourly.biz_date.in_(base_dates), Hourly.store_id.in_(cutoffs))):
                stamp = cutoffs[h.store_id]
                share = min(1, max(0, stamp.hour + stamp.minute/60 - h.hour))
                vals = partial.setdefault((h.store_id,h.biz_date), [0.,0.,0.])
                vals[0] += h.cents * share / 100
                vals[1] += h.orders * share
                vals[2] += h.traffic * share
    else:
        cutoffs = {}
    used_dates = sorted({r.biz_date for r in rows})
    acc: dict[str, dict[str, float]] = {}
    for r in rows:
        revenue,orders,traffic,waste = r.revenue,r.orders,r.traffic,r.waste_cost
        if r.store_id in cutoffs:
            values = partial.get((r.store_id,r.biz_date))
            if not values or values[1] < 1:
                continue
            revenue,orders,traffic = values
            waste *= safe_div(revenue,r.revenue)
        slot = acc.setdefault(r.store_id, {"revenue": 0.0, "orders": 0.0, "traffic": 0.0, "waste_cost": 0.0, "n": 0})
        slot["revenue"] += revenue
        slot["orders"] += orders
        slot["traffic"] += traffic
        slot["waste_cost"] += waste
        slot["n"] += 1

    result: dict[str, dict] = {}
    for store_id, slot in acc.items():
        store = store_map.get(store_id)
        table_count = store.table_count if store else 0
        n = max(slot["n"], 1)
        result[store_id] = derive_metrics(
            revenue=slot["revenue"] / n,
            orders=round(slot["orders"] / n),
            traffic=round(slot["traffic"] / n),
            waste_cost=slot["waste_cost"] / n,
            table_count=table_count,
        )
        # 跨日均值可能含不足一分的部分，保留到汇总、变化率计算之后再格式化。
        result[store_id]["revenue"] = slot["revenue"] / n
        result[store_id]["sample_days"] = n
    return result, used_dates


def get_prev_period(start: date, end: date) -> tuple[date, date]:
    """紧邻的等长上一周期（用于趋势/周报复盘对比）。"""
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


def dates_in_range(start: date, end: date) -> list[date]:
    """闭区间日期列表。"""
    days = (end - start).days
    if days < 0:
        return []
    return [start + timedelta(days=i) for i in range(days + 1)]


def date_cn(d: date) -> str:
    """中文日期标签：12月14日（周六）。"""
    return f"{d.month}月{d.day}日（{weekday_cn(d)}）"


# ---------- 展示格式化 ----------
def fmt_money(value: float | None, digits: int = 0) -> str:
    """人民币金额：¥1,234；过万自动以“万”为单位。"""
    if value is None:
        return "—"
    if abs(value) >= 100000:
        return f"¥{value / 10000:,.1f}万"
    return f"¥{value:,.{digits}f}"


def fmt_money_exact(value: float | None) -> str:
    """人民币金额（千分位，保留到分）。"""
    if value is None:
        return "—"
    return f"¥{value:,.2f}"


def fmt_int(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.0f}"


def fmt_pct(value: float | None, with_sign: bool = True) -> str:
    """百分比：+3.2% / -12.4%；None → —。"""
    if value is None:
        return "—"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.1f}%"


def fmt_pp(value: float | None) -> str:
    """百分点差值：+2.1pp / -0.5pp。"""
    if value is None:
        return "—"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.1f}pp"
