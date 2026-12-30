"""经营总览服务：KPI、近 30 天趋势、区域/城市拆解、异常门店与智能体运行指标。"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..cache import cache
from ..models import DailyMetric, DiagnosisRecord, ScheduleAdvice, WecomMessage
from . import diagnosis as diag_service
from . import qa as qa_service
from .metrics import (
    aggregate_snapshots,
    compute_changes,
    derive_metrics,
    fmt_int,
    fmt_money,
    fmt_money_exact,
    fmt_pct,
    fmt_pp,
    get_baseline_same_weekday,
    get_latest_date,
    get_metrics_for_date,
    get_store_scope,
    weekday_cn,
)
from .nlu import CHG_KEY_BY_METRIC


def _kpi_card(key: str, label: str, target: dict, changes: dict, *, kind: str = "money", positive_is_good: bool = True) -> dict:
    value = target.get(key)
    chg_key = "waste_rate_diff" if key == "waste_rate" else CHG_KEY_BY_METRIC.get(key, key + "_chg")
    chg = changes.get(chg_key)
    if kind == "money":
        display = fmt_money_exact(value)
        sub = fmt_money(value)
        unit = "元"
    elif kind == "int":
        display = fmt_int(value)
        sub = ""
        unit = "单" if key == "orders" else "人"
    elif kind == "money1":
        display = f"¥{value:,.1f}" if value is not None else "—"
        sub = ""
        unit = "元"
    elif kind == "rate2":
        display = f"{value:.2f}" if value is not None else "—"
        sub = ""
        unit = "次"
    else:  # percent
        display = f"{value:.1f}%" if value is not None else "—"
        sub = ""
        unit = "%"
    return {
        "key": key, "label": label, "value": round(value, 2) if value is not None else None,
        "display": display, "sub": sub, "unit": unit,
        "chg": chg, "chg_display": fmt_pp(chg) if key == "waste_rate" else fmt_pct(chg),
        "direction": "flat" if chg is None or abs(chg) < 0.05 else ("up" if chg > 0 else "down"),
        "positive_is_good": positive_is_good,
    }


def get_overview(db: Session, *, region: str | None = None, store_id: str | None = None) -> dict:
    """总览数据（带 30 秒缓存，诊断扫描/问数/推送后自动失效）。"""
    latest = get_latest_date(db)
    limited = bool(db.info.get("scope"))
    # 店长和区域运营不展示问答统计，写入问答日志不应使其经营数据失效。
    stats_version = None if limited else cache.aggregate_key("qa-stats:")
    key = cache.aggregate_key("overview:", latest.isoformat(), region, store_id, limited, stats_version)
    return cache.remember(key, lambda: _build_overview(db, latest, region, store_id, limited), 30)


def _build_overview(db, latest, region, store_id, limited):
    stores = get_store_scope(db, region=region, store_id=store_id)
    store_map = {s.id: s for s in stores}
    store_ids = list(store_map.keys())
    if not stores:
        return {"date": latest.isoformat(), "weekday": weekday_cn(latest), "store_count": 0, "region": region, "store_id": store_id}

    # 1) 当日 KPI 与基线对比
    rows = get_metrics_for_date(db, latest, store_ids)
    target_acc = {"revenue": 0.0, "orders": 0, "traffic": 0, "waste_cost": 0.0, "table_count": 0}
    for r in rows.values():
        st = store_map[r.store_id]
        target_acc["revenue"] += float(r.revenue)
        target_acc["orders"] += int(r.orders)
        target_acc["traffic"] += int(r.traffic)
        target_acc["waste_cost"] += float(r.waste_cost)
        target_acc["table_count"] += st.table_count
    target = derive_metrics(**target_acc) if rows else None
    baseline_map, baseline_dates = get_baseline_same_weekday(db, latest, store_ids=store_ids, store_map=store_map)
    base = aggregate_snapshots(list(baseline_map.values())) if baseline_map else None
    changes = compute_changes(target, base) if target and base else {}

    kpis: list[dict] = []
    if target:
        kpis = [
            _kpi_card("revenue", "营业额", target, changes, kind="money"),
            _kpi_card("orders", "订单量", target, changes, kind="int"),
            _kpi_card("traffic", "客流", target, changes, kind="int"),
            _kpi_card("avg_ticket", "客单价", target, changes, kind="money1"),
            _kpi_card("table_turnover", "翻台率", target, changes, kind="rate2"),
            _kpi_card("waste_rate", "损耗率", target, changes, kind="percent", positive_is_good=False),
        ]

    # 2) 近 30 天趋势
    trend_start = latest - timedelta(days=29)
    trend_rows = db.execute(
        select(
            DailyMetric.biz_date, func.sum(DailyMetric.revenue), func.sum(DailyMetric.orders),
            func.sum(DailyMetric.traffic), func.sum(DailyMetric.waste_cost),
        )
        .where(DailyMetric.biz_date >= trend_start, DailyMetric.biz_date <= latest, DailyMetric.store_id.in_(store_ids))
        .group_by(DailyMetric.biz_date)
        .order_by(DailyMetric.biz_date)
    ).all()
    tc_total = sum(s.table_count for s in stores)
    trend_lookup = {r[0]: r for r in trend_rows}
    trend: list[dict] = []
    for i in range(30):
        d = trend_start + timedelta(days=i)
        r = trend_lookup.get(d)
        if r:
            snap = derive_metrics(revenue=float(r[1] or 0), orders=int(r[2] or 0), traffic=int(r[3] or 0), waste_cost=float(r[4] or 0), table_count=tc_total)
            trend.append({
                "date": d.isoformat(), "label": d.strftime("%m-%d"),
                "revenue": snap["revenue"], "orders": snap["orders"], "traffic": snap["traffic"], "avg_ticket": snap["avg_ticket"],
            })
        else:
            trend.append({"date": d.isoformat(), "label": d.strftime("%m-%d"), "revenue": 0, "orders": 0, "traffic": 0, "avg_ticket": 0})

    # 3) 拆解：集团→区域；区域→城市；门店→分星期
    breakdown: dict
    if store_id:
        weekday_acc: dict[int, dict] = {i: {"revenue": 0.0, "n": 0} for i in range(7)}
        since = latest - timedelta(days=27)
        wd_rows = db.execute(
            select(DailyMetric.biz_date, DailyMetric.revenue).where(
                DailyMetric.store_id == store_id, DailyMetric.biz_date >= since, DailyMetric.biz_date <= latest
            )
        ).all()
        for biz_date, revenue in wd_rows:
            slot = weekday_acc[biz_date.weekday()]
            slot["revenue"] += float(revenue)
            slot["n"] += 1
        breakdown = {
            "title": "本店近 4 周分星期日均营业额",
            "dimension": "weekday", "unit": "元",
            "rows": [
                {"name": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][i], "revenue": round(v["revenue"] / v["n"], 2) if v["n"] else 0, "avg_ticket": None, "revenue_chg": None}
                for i, v in weekday_acc.items()
            ],
        }
    else:
        t_rows = list(rows.values())
        b_map = baseline_map
        groups: dict[str, dict] = {}
        for r in t_rows:
            st = store_map[r.store_id]
            g = st.city if region else st.region
            slot = groups.setdefault(g, {"revenue": 0.0, "orders": 0, "traffic": 0, "waste_cost": 0.0, "table_count": 0, "b_revenue": 0.0, "b_n": 0})
            slot["revenue"] += float(r.revenue); slot["orders"] += int(r.orders); slot["traffic"] += int(r.traffic)
            slot["waste_cost"] += float(r.waste_cost); slot["table_count"] += st.table_count
        for sid, snap in b_map.items():
            st = store_map.get(sid)
            if st is None:
                continue
            g = st.city if region else st.region
            slot = groups.setdefault(g, {"revenue": 0.0, "orders": 0, "traffic": 0, "waste_cost": 0.0, "table_count": 0, "b_revenue": 0.0, "b_n": 0})
            slot["b_revenue"] += snap["revenue"]
            slot["b_n"] += 1
        b_rows = []
        for g, v in groups.items():
            avg_ticket = v["revenue"] / v["orders"] if v["orders"] else 0
            chg = round((v["revenue"] - v["b_revenue"]) / v["b_revenue"] * 100, 2) if v["b_n"] and v["b_revenue"] else None
            b_rows.append({"name": g, "revenue": round(v["revenue"], 2), "avg_ticket": round(avg_ticket, 2), "revenue_chg": chg})
        b_rows.sort(key=lambda x: x["revenue"], reverse=True)
        dim_name = "城市" if region else "区域"
        breakdown = {"title": f"各{dim_name}营业额对比（{latest.month}月{latest.day}日）", "dimension": dim_name, "unit": "元", "rows": b_rows}

    # 4) 异常诊断摘要
    summary = diag_service.get_summary(db, latest, region=region, store_id=store_id) if stores else None

    # 5) 智能体运行指标（迭代依据）
    ops = {}
    if not limited:
        qa_stats = qa_service.qa_stats(db)
        handled_count = db.scalar(select(func.count()).select_from(DiagnosisRecord).where(DiagnosisRecord.adopted.is_not(None))) or 0
        adopted_count = db.scalar(select(func.count()).select_from(DiagnosisRecord).where(DiagnosisRecord.adopted.is_(True))) or 0
        advice_count = db.scalar(select(func.count()).select_from(ScheduleAdvice)) or 0
        pushed_count = db.scalar(select(func.count()).select_from(ScheduleAdvice).where(ScheduleAdvice.pushed.is_(True))) or 0
        wecom_count = db.scalar(select(func.count()).select_from(WecomMessage)) or 0
        from .knowledge_versions import catalog
        scope = ({"type":"store","value":store_id} if store_id else
                 {"type":"region","value":region} if region else None)
        doc_count = len(catalog(db, scope))
        diag_total = db.scalar(select(func.count()).select_from(DiagnosisRecord)) or 0
        ops = {
            "qa_total": qa_stats["total"],
            "qa_hit_rate": qa_stats["hit_rate"],
            "qa_hits": qa_stats["hits"],
            "qa_satisfaction": qa_stats["satisfaction"],
            "qa_avg_latency_ms": qa_stats["avg_latency_ms"],
            "diag_records": diag_total,
            "diag_handled": handled_count,
            "diag_adopted": adopted_count,
            "diag_adoption_rate": round(adopted_count / handled_count * 100, 1) if handled_count else None,
            "advice_total": advice_count,
            "advice_pushed": pushed_count,
            "wecom_messages": wecom_count,
            "knowledge_docs": doc_count,
        }

    data = {
        "date": latest.isoformat(),
        "weekday": weekday_cn(latest),
        "store_count": len(stores),
        "region": region,
        "store_id": store_id,
        "scope_label": store_map[store_id].name if store_id and store_id in store_map else (f"{region}区域" if region else "全国"),
        "kpis": kpis,
        "trend": trend,
        "breakdown": breakdown,
        "baseline_dates": [d.isoformat() for d in baseline_dates],
        "anomalies": {
            "flagged_stores": summary["flagged_stores"] if summary else 0,
            "record_count": summary["record_count"] if summary else 0,
            "by_severity": summary["by_severity_stores"] if summary else {"高": 0, "中": 0, "低": 0},
            "by_rule": summary["by_rule"] if summary else [],
            "top": [
                {
                    "id": r["id"], "store_id": r["store_id"], "store_name": r["store_name"], "region": r["region"],
                    "rule_name": r["rule_name"], "cause_category": r["cause_category"], "severity": r["severity"],
                    "revenue": r["target"].get("revenue"), "revenue_chg": r["changes"].get("revenue_chg"),
                    "traffic_chg": r["changes"].get("traffic_chg"), "ticket_chg": r["changes"].get("ticket_chg"),
                }
                for r in (summary["top_stores"][:5] if summary else [])
            ],
        },
        "ops": ops,
    }
    return data
