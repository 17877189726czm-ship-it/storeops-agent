"""演示数据生成：数百家门店近 12 周经营数据 + 注入可诊断的异常 + 库存 + 规则 + 知识库。

设计要点：
- 完全确定性（固定随机种子），每次初始化结果一致，便于演示与测试；
- 在最近 1–4 天按类型注入 6 类异动（客流下滑/客单价下滑/量价齐跌/折扣过度/转化下滑/损耗异常），
  使得规则引擎在“昨天”的扫描中能稳定命中，支撑“问数—诊断—排班—复盘”闭环演示。
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from .sync_models import Version
from .defaults import (
    CITY_LANDMARKS,
    FORMATS,
    GIVEN_NAMES,
    INGREDIENTS,
    REGION_CITIES,
    RULE_DEFAULTS,
    STORE_FORMATS,
    SURNAMES,
)
from .knowledge_data import KNOWLEDGE_DOCS
from .models import (
    DailyMetric,
    DiagnosisArchive,
    DiagnosisRecord,
    DiagnosisRule,
    InventoryItem,
    KnowledgeDoc, KnowledgeTrash, KnowledgeVersion,
    WorkflowRun,
    QaLog,
    ReviewReport,
    ScheduleAdvice,
    Store,
    WecomMessage,
)
from .services.metrics import get_holiday_factor

WEEKDAY_FACTORS = [0.86, 0.90, 0.93, 0.97, 1.08, 1.22, 1.15]  # 周一..周日
ANOMALY_TYPES = ["traffic", "ticket", "volume", "promo", "conversion", "waste"]
ANOMALY_WEIGHTS = [0.26, 0.21, 0.11, 0.13, 0.14, 0.15]


def _month_day(d: date) -> str:
    return f"{d.month}月{d.day}日"


def build_store_profiles(rng: random.Random, num_stores: int) -> list[dict]:
    """生成门店档案与经营基线（不落库，供指标生成使用）。"""
    city_pairs: list[tuple[str, str]] = []
    region_count = len(REGION_CITIES)
    per_region_city_idx: dict[str, int] = {r: 0 for r in REGION_CITIES}
    # 轮询分配到各区域城市，保证区域/城市门店数量均衡
    while len(city_pairs) < num_stores:
        for region, cities in REGION_CITIES.items():
            city = cities[per_region_city_idx[region] % len(cities)]
            per_region_city_idx[region] += 1
            city_pairs.append((region, city))
            if len(city_pairs) >= num_stores:
                break

    landmark_counter: dict[str, int] = {}
    format_weights = [0.38, 0.30, 0.20, 0.12]
    profiles: list[dict] = []
    for idx, (region, city) in enumerate(city_pairs, start=1):
        fmt = rng.choices(FORMATS, weights=format_weights, k=1)[0]
        fmt_cfg = STORE_FORMATS[fmt]
        landmark_idx = landmark_counter.get(city, 0)
        landmark_counter[city] = landmark_idx + 1
        landmark = CITY_LANDMARKS[landmark_idx % len(CITY_LANDMARKS)]
        name = f"{city}{landmark}店"
        if landmark_idx >= len(CITY_LANDMARKS):
            name = f"{city}{landmark}{landmark_idx // len(CITY_LANDMARKS) + 1}号店"

        seats = rng.choice([88, 96, 104, 112, 120, 132, 144, 160, 176])
        base_orders = rng.uniform(72, 225) * fmt_cfg["orders_factor"]
        base_ticket = rng.uniform(42, 64) * fmt_cfg["ticket_factor"]
        conversion = rng.uniform(0.54, 0.68)
        manager = rng.choice(SURNAMES) + rng.choice(GIVEN_NAMES)
        profiles.append(
            {
                "id": f"S{idx:04d}",
                "name": name,
                "region": region,
                "city": city,
                "store_format": fmt,
                "seats": seats,
                "table_count": max(12, seats // 4),
                # 编制按基准订单量测算（约每 30 单配 1 人，最低 5 人），保证正常日与高峰日之间有人手弹性
                "staff_quota": max(5, int(base_orders / 30.5 + 0.5)),
                "opened_year": rng.randint(2016, 2025),
                "manager_name": manager,
                "status": "营业中",
                "base_orders": base_orders,
                "base_ticket": base_ticket,
                "conversion": conversion,
                "waste_rate_base": rng.uniform(0.022, 0.038),
            }
        )
    return profiles


def build_holidays(rng: random.Random, profiles: list[dict], days: int, end_date: date) -> list[dict]:
    """为最近几天分配异常类型与开始时间（持续到数据截止日）。"""
    num = len(profiles)
    k = max(12, round(num * 0.14))
    chosen = rng.sample(range(num), min(k, num))
    type_weights = list(ANOMALY_WEIGHTS)
    result: list[dict] = []
    for i, idx in enumerate(chosen):
        atype = ANOMALY_TYPES[i % len(ANOMALY_TYPES)] if i < len(ANOMALY_TYPES) else rng.choices(ANOMALY_TYPES, weights=type_weights, k=1)[0]
        # 重新按权重抽样，保证类型分布自然；但至少覆盖每一种类型
        if i >= len(ANOMALY_TYPES):
            atype = rng.choices(ANOMALY_TYPES, weights=type_weights, k=1)[0]
        offset = rng.choice([0, 0, 0, 0, 1, 1, 2, 3])  # 距截止日几天开始
        start = end_date - timedelta(days=min(offset, days - 1))
        item: dict = {"index": idx, "type": atype, "start": start}
        if atype == "traffic":
            item["traffic_factor"] = rng.uniform(0.64, 0.74)
        elif atype == "ticket":
            item["ticket_factor"] = rng.uniform(0.80, 0.87)
        elif atype == "volume":
            item["traffic_factor"] = rng.uniform(0.80, 0.87)
            item["ticket_factor"] = rng.uniform(0.84, 0.89)
        elif atype == "promo":
            item["traffic_factor"] = rng.uniform(1.11, 1.20)
            item["ticket_factor"] = rng.uniform(0.84, 0.89)
        elif atype == "conversion":
            item["conversion_factor"] = rng.uniform(0.82, 0.89)
        elif atype == "waste":
            item["waste_rate"] = rng.uniform(0.082, 0.110)
        result.append(item)
    return result


def seed_database(
    db: Session,
    *,
    num_stores: int = 240,
    days: int = 84,
    seed: int = 42,
    end_date: date | None = None,
    force: bool = False,
) -> dict:
    """初始化演示数据。已有门店数据时默认跳过。

    Args:
        db: 数据库会话
        num_stores: 门店数量
        days: 生成最近多少天的日经营数据
        seed: 随机种子（确定性）
        end_date: 数据截止日期，默认昨天
        force: 为 True 时清空业务表后重建

    Returns:
        初始化摘要（门店数、指标行数、日期范围、注入异常数等）
    """
    existing = db.scalar(select(func.count()).select_from(Store)) or 0
    if existing > 0 and not force:
        latest = db.scalar(select(func.max(DailyMetric.biz_date)))
        earliest = db.scalar(select(func.min(DailyMetric.biz_date)))
        return {"skipped": True, "stores": existing, "start": earliest, "end": latest}

    if force:
        db.execute(delete(Version).where(Version.source == "seed_inventory"))
        for model in (
            DiagnosisArchive, DiagnosisRecord, DiagnosisRule, ScheduleAdvice, WecomMessage, ReviewReport,
            WorkflowRun, QaLog, InventoryItem, DailyMetric, KnowledgeVersion, KnowledgeTrash, KnowledgeDoc, Store,
        ):
            db.execute(delete(model))
        db.commit()

    rng = random.Random(seed)
    end_date = end_date or (date.today() - timedelta(days=1))
    start_date = end_date - timedelta(days=days - 1)

    # 1) 门店档案
    profiles = build_store_profiles(rng, num_stores)
    db.execute(
        insert(Store),
        [
            {
                "id": p["id"], "name": p["name"], "region": p["region"], "city": p["city"],
                "store_format": p["store_format"], "seats": p["seats"], "table_count": p["table_count"],
                "staff_quota": p["staff_quota"], "opened_year": p["opened_year"],
                "manager_name": p["manager_name"], "status": p["status"],
            }
            for p in profiles
        ],
    )

    # 2) 异常注入计划
    anomalies = build_holidays(rng, profiles, days, end_date)
    anomaly_by_store: dict[str, list[dict]] = {}
    for a in anomalies:
        anomaly_by_store.setdefault(profiles[a["index"]]["id"], []).append(a)

    # 3) 日经营指标
    metric_rows: list[dict] = []
    for p in profiles:
        base_traffic = p["base_orders"] / p["conversion"]
        active_anomalies = anomaly_by_store.get(p["id"], [])
        for offset in range(days):
            d = start_date + timedelta(days=offset)
            wf = WEEKDAY_FACTORS[d.weekday()]
            trend = 1.0 + 0.05 * (offset / max(days - 1, 1))
            hf, _holiday_name = get_holiday_factor(d)

            traffic_f, ticket_f, conv_f, waste_rate_fixed = 1.0, 1.0, 1.0, None
            for a in active_anomalies:
                if d >= a["start"]:
                    traffic_f *= a.get("traffic_factor", 1.0)
                    ticket_f *= a.get("ticket_factor", 1.0)
                    conv_f *= a.get("conversion_factor", 1.0)
                    if a.get("waste_rate") is not None:
                        waste_rate_fixed = a["waste_rate"]

            traffic_raw = base_traffic * wf * trend * hf * traffic_f * rng.uniform(0.965, 1.035)
            orders_raw = traffic_raw * p["conversion"] * conv_f * rng.uniform(0.97, 1.03)
            traffic = max(1, round(traffic_raw))
            orders = max(1, min(traffic, round(orders_raw)))
            avg_ticket = p["base_ticket"] * ticket_f * rng.uniform(0.98, 1.02)
            revenue = round(orders * avg_ticket, 2)

            if waste_rate_fixed is not None:
                waste_rate = waste_rate_fixed * rng.uniform(0.95, 1.05)
            else:
                waste_rate = p["waste_rate_base"] * rng.uniform(0.85, 1.15)
            waste_cost = round(revenue * waste_rate, 2)
            on_duty = max(2, round(p["staff_quota"] * wf * rng.uniform(0.9, 1.05)))

            metric_rows.append(
                {
                    "store_id": p["id"], "biz_date": d, "revenue": revenue, "orders": orders,
                    "traffic": traffic, "waste_cost": waste_cost, "on_duty_staff": on_duty,
                    "source": "POS/库存",
                }
            )

    chunk_size = 4000
    for i in range(0, len(metric_rows), chunk_size):
        db.execute(insert(DailyMetric), metric_rows[i : i + chunk_size])

    # 4) 库存快照（含少量缺货风险 / 积压风险门店）
    fresh_indexes = [j for j, ing in enumerate(INGREDIENTS) if ing["shelf_life_days"] <= 2]
    short_stores = set(rng.sample(range(num_stores), max(2, num_stores // 40)))
    remain = [i for i in range(num_stores) if i not in short_stores]
    over_stores = set(rng.sample(remain, max(2, num_stores // 40)))

    inventory_rows: list[dict] = []
    for idx, p in enumerate(profiles):
        for j, ing in enumerate(INGREDIENTS):
            avg_daily_usage = p["base_orders"] * ing["usage_per_order"]
            target_cov = ing["target_coverage_days"]
            if ing["shelf_life_days"] <= 2:
                stock_days = rng.uniform(1.15, 2.3)
            else:
                stock_days = target_cov * rng.uniform(0.75, 1.4)
            if idx in short_stores and j == fresh_indexes[idx % len(fresh_indexes)]:
                stock_days = rng.uniform(0.35, 0.62)
            if idx in over_stores and j == fresh_indexes[(idx + 1) % len(fresh_indexes)]:
                stock_days = ing["shelf_life_days"] + rng.uniform(0.8, 1.8)
            stock_qty = round(avg_daily_usage * stock_days, 2)
            if ing["unit"] == "个":
                stock_qty = float(max(1, round(stock_qty)))
            inventory_rows.append(
                {
                    "store_id": p["id"], "ingredient": ing["ingredient"], "category": ing["category"],
                    "unit": ing["unit"], "stock_qty": stock_qty,
                    "avg_daily_usage": round(avg_daily_usage, 3),
                    "usage_per_order": ing["usage_per_order"],
                    "shelf_life_days": ing["shelf_life_days"],
                    "target_coverage_days": target_cov,
                    "unit_cost": ing["unit_cost"],
                    "updated_date": end_date,
                }
            )
    for i in range(0, len(inventory_rows), chunk_size):
        db.execute(insert(InventoryItem), inventory_rows[i : i + chunk_size])

    # 本地库存只在实际生成时记录时间，不能冒充上游同步版本。
    generated = datetime.now()
    db.execute(insert(Version), [
        dict(source="seed_inventory", store_id=profile["id"], biz_date=end_date, stamp=generated)
        for profile in profiles
    ])

    seed_reference(db)
    db.commit()
    return {
        "skipped": False, "stores": len(profiles), "metrics": len(metric_rows),
        "start": start_date, "end": end_date, "anomaly_stores": len(anomalies),
        "anomaly_types": sorted({a["type"] for a in anomalies}),
    }


def seed_reference(db: Session) -> None:
    """只初始化规则与知识库，外部同步模式不生成业务数据。"""
    if db.scalar(select(DiagnosisRule.id).limit(1)):
        return
    db.add_all(
        [
            DiagnosisRule(
                code=r["code"], name=r["name"], cause_category=r["cause_category"],
                description=r["description"], severity=r["severity"],
                condition_json=_json_dumps(r["condition"]), suggestion=r["suggestion"], enabled=True,
            )
            for r in RULE_DEFAULTS
        ]
    )
    db.add_all(
        [
            KnowledgeDoc(doc_type=d["doc_type"], title=d["title"], tags=d["tags"], content=d["content"], source=d["source"])
            for d in KNOWLEDGE_DOCS
        ]
    )


def _json_dumps(obj: object) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)


if __name__ == "__main__":  # 便于在 PyCharm 中单独执行数据初始化
    from ..database import SessionLocal, init_db

    init_db()
    with SessionLocal() as session:
        info = seed_database(session, force=True)
        print("seed done:", info)
