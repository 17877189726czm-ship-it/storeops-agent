"""经营问数服务：自然语言 → 结构化查询（Dify/通义千问 + 规则兜底）→ 取数/诊断/知识检索 → 图表 + 解读。"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import date, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .. import monitoring
from ..auth import log_metadata
from ..cache import cache
from ..defaults import INGREDIENTS, METRIC_META
from ..models import DailyMetric, DiagnosisRecord, InventoryItem, QaLog, Store
from . import charts, dialogue, narrative
from .narrative import supported as _supported_narrative
from . import diagnosis as diag_service
from . import knowledge as kb_service
from . import scheduling as schedule_service
from .llm import LLMGateway, LLMResult, extract_json, llm_gateway
from .metrics import (
    compute_changes,
    matches_threshold,
    derive_metrics,
    fmt_int,
    fmt_money,
    fmt_money_exact,
    fmt_pct,
    fmt_pp,
    get_baseline_same_weekday,
    get_latest_date,
    get_metrics_for_date,
    get_prev_period,
    get_store_scope,
    weekday_cn,
)
from .nlu import (
    CHG_KEY_BY_METRIC,
    build_parse_prompt,
    merge_with_context,
    validated_model_query,
    parse_with_rules,
    resolve_time_range,
)

BASE_METRICS = ["revenue", "orders", "traffic", "avg_ticket", "table_turnover", "waste_rate", "conversion_rate"]


# 取数与聚合工具
# =====================================================================
def _acc() -> dict:
    return {"revenue": 0.0, "orders": 0, "traffic": 0, "waste_cost": 0.0, "table_count": 0, "n": 0}


def _acc_add_row(acc: dict, row, table_count: int) -> None:
    acc["revenue"] += float(row.revenue)
    acc["orders"] += int(row.orders)
    acc["traffic"] += int(row.traffic)
    acc["waste_cost"] += float(row.waste_cost)
    acc["table_count"] += int(table_count)
    acc["n"] += 1


def _acc_add_snapshot(acc: dict, snap: dict) -> None:
    acc["revenue"] += snap.get("revenue", 0.0)
    acc["orders"] += snap.get("orders", 0)
    acc["traffic"] += snap.get("traffic", 0)
    acc["waste_cost"] += snap.get("waste_cost", 0.0)
    acc["table_count"] += snap.get("table_count", 0)
    acc["n"] += 1


def _acc_snapshot(acc: dict) -> dict | None:
    if acc["n"] == 0:
        return None
    return derive_metrics(
        revenue=acc["revenue"], orders=acc["orders"], traffic=acc["traffic"],
        waste_cost=acc["waste_cost"], table_count=acc["table_count"],
    )


def _fetch_period_rows(db: Session, start: date, end: date, store_ids: list[str]) -> list:
    if not store_ids:
        return []
    stmt = (
        select(
            DailyMetric.store_id, DailyMetric.biz_date, DailyMetric.revenue, DailyMetric.orders,
            DailyMetric.traffic, DailyMetric.waste_cost,
        )
        .where(DailyMetric.biz_date >= start, DailyMetric.biz_date <= end, DailyMetric.store_id.in_(store_ids))
        .order_by(DailyMetric.biz_date)
    )
    return list(db.execute(stmt).all())


def _fmt_metric(metric: str, value: float | None, exact: bool = False) -> str:
    if value is None:
        return "—"
    if metric == "revenue":
        return fmt_money_exact(value) if exact else fmt_money(value)
    if metric == "avg_ticket":
        return f"¥{value:,.1f}"
    if metric in ("orders", "traffic"):
        return fmt_int(value)
    if metric == "table_turnover":
        return f"{value:.2f}"
    if metric in ("waste_rate", "conversion_rate"):
        return f"{value:.1f}%"
    if metric == "waste_rate_diff":
        return fmt_pp(value)
    if metric.endswith("_chg"):
        return fmt_pct(value)
    return f"{value:,.2f}"


def _metric_label(metric: str) -> str:
    return METRIC_META.get(metric, {}).get("label", metric)


def _condition_text(cond):
    if not cond:
        return ""
    symbol = {"<=": "≤", ">=": "≥"}.get(cond["op"], cond["op"])
    return f"（{_metric_label(cond['metric'])} {symbol} {cond['value']:g}）"


def _metric_unit(metric: str) -> str:
    return METRIC_META.get(metric, {}).get("unit", "")


def _date_phrase(start: date, end: date, data_end: date) -> str:
    if start == end == date.today():
        return "今天"
    if start == end == date.today() - timedelta(days=1):
        return "昨天"
    if start == end == date.today() - timedelta(days=2):
        return "前天"
    if end == data_end and start == data_end - timedelta(days=6):
        return "近7天"
    if start == end:
        return start.isoformat()
    return f"{start.isoformat()}至{end.isoformat()}"


def _filter_desc(filters: dict, stores_count: int) -> str:
    parts = []
    if filters.get("regions"):
        parts.append("区域=" + "、".join(filters["regions"]))
    if filters.get("cities"):
        parts.append("城市=" + "、".join(filters["cities"]))
    if filters.get("formats"):
        parts.append("店型=" + "、".join(filters["formats"]))
    if filters.get("store_ids"):
        parts.append("门店=" + "、".join(filters["store_ids"]))
    return "；".join(parts) if parts else "全部门店"


def _footnotes(data_end: date) -> list[str]:
    return [
        "口径：营业额=POS 实收（扣除折扣）；客单价=营业额÷订单量；翻台率=订单量÷桌数；损耗率=报损金额÷营业额。",
        "基线：单日对比取前 4 个同星期几日均值；多日对比取紧邻的等长上一周期。",
        f"数据来源：门店 POS / 库存系统，数据截至 {data_end.isoformat()}。",
    ]


# =====================================================================
# 角色范围与门店识别
# =====================================================================
def _resolve_store_mentions(db: Session, text: str, parsed: dict) -> str | None:
    """从自然语言中识别门店名称或编号，写入 filters.store_ids / dimension。"""
    norm = (text or "").lower().translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if parsed["filters"].get("store_ids"):
        return parsed["filters"]["store_ids"][0]
    stmt = select(Store.id, Store.name)
    # 简称至少四字。中英文查询先按前四字缩小候选，其他文字保留 Python 的 Unicode 大小写规则。
    if re.fullmatch(r"[\x00-\x7f一-鿿，。？！、]+", norm):
        stmt = stmt.where(func.instr(norm, func.lower(func.substr(Store.name, 1, 4))) > 0)
    stores = db.execute(stmt).all()
    # 优先匹配完整店名，其次去掉“店”字
    for store in stores:
        if store.name.lower() in norm:
            parsed["filters"]["store_ids"] = [store.id]
            return store.id
    for store in stores:
        short = store.name[:-1] if store.name.endswith("店") else store.name
        if len(short) >= 4 and short.lower() in norm:
            parsed["filters"]["store_ids"] = [store.id]
            return store.id
    return None


def _effective_stores(db: Session, scope: dict, parsed: dict) -> tuple[list[Store], str]:
    """应用角色数据范围 + 查询过滤条件，返回可用门店列表与范围提示。"""
    scope_type = scope.get("type") or "group"
    scope_value = scope.get("value") or ""
    f = parsed["filters"]
    note = ""

    if scope_type == "store":
        st = db.get(Store, scope_value) if scope_value else None
        if st is None:
            return [], "未指定有效门店。"
        if f.get("store_ids") and st.id not in f["store_ids"]:
            note = "当前为店长视角，仅可查看本门店数据。"
        elif f.get("regions") and st.region not in f["regions"]:
            note = "当前为店长视角，仅可查看本门店数据。"
        elif f.get("cities") and st.city not in f["cities"]:
            note = "当前为店长视角，仅可查看本门店数据。"
        elif f.get("formats") and st.store_format not in f["formats"]:
            note = "当前为店长视角，仅可查看本门店数据。"
        parsed["filters"] = {"regions": [], "cities": [], "formats": [], "store_ids": [st.id]}
        return [st], note

    if scope_type == "region":
        reg = scope_value
        scope_stores = get_store_scope(db, region=reg)
        if f.get("regions") and reg not in f["regions"]:
            note = f"当前为区域运营视角，仅可查看{reg}区域数据。"
        cities = {s.city for s in scope_stores}
        ids = {s.id for s in scope_stores}
        eff_cities = [c for c in f.get("cities", []) if c in cities]
        eff_ids = [i for i in f.get("store_ids", []) if i in ids]
        if f.get("cities") and not eff_cities:
            return [], note or f"查询的城市不在{reg}区域内。"
        if f.get("store_ids") and not eff_ids:
            return [], note or f"查询的门店不在{reg}区域内。"
        parsed["filters"] = {
            "regions": [reg], "cities": eff_cities,
            "formats": list(f.get("formats", [])), "store_ids": eff_ids,
        }
        eff = [
            s for s in scope_stores
            if (not eff_cities or s.city in eff_cities)
            and (not f.get("formats") or s.store_format in f["formats"])
            and (not eff_ids or s.id in eff_ids)
        ]
        return eff, note

    # group：按查询条件过滤
    stores = get_store_scope(db)
    eff = [
        s for s in stores
        if (not f.get("regions") or s.region in f["regions"])
        and (not f.get("cities") or s.city in f["cities"])
        and (not f.get("formats") or s.store_format in f["formats"])
        and (not f.get("store_ids") or s.id in f["store_ids"])
    ]
    return eff, note


# =====================================================================
# 执行器：排名 / 对比 / 趋势 / 概况
# =====================================================================
def _build_entities(
    db: Session,
    stores: list[Store],
    start: date,
    end: date,
    dimension: str,
) -> list[dict]:
    """按维度聚合目标期与基线期，返回实体列表（含 values / chg / agg / baseline_agg）。"""
    store_map = {s.id: s for s in stores}
    store_ids = list(store_map.keys())
    if not store_ids:
        return []

    entities: dict[str, dict] = {}

    def ent_for(st: Store) -> dict:
        key = st.id if dimension == "store" else getattr(st, {"region": "region", "city": "city", "format": "store_format"}.get(dimension, "region"))
        label = st.name if dimension == "store" else key
        if key not in entities:
            entities[key] = {"key": key, "label": label, "agg": _acc(), "base": _acc(), "store_ids": set()}
        entities[key]["store_ids"].add(st.id)
        return entities[key]

    def add_row(row, field: str) -> None:
        st = store_map.get(row.store_id)
        if st is None:
            return
        e = ent_for(st)
        _acc_add_row(e[field], row, st.table_count)

    if start == end:
        # 单日：目标期取当日记录，基线取前 4 个同星期几日均值（每店加入一次，table_count 保持单日口径）
        for row in get_metrics_for_date(db, start, store_ids).values():
            add_row(row, "agg")
        baseline_map, _base_dates = get_baseline_same_weekday(db, start, store_ids=store_ids, store_map=store_map)
        for sid, snap in baseline_map.items():
            st = store_map.get(sid)
            if st is None:
                continue
            entity = ent_for(st)
            entity["baseline_days"] = min(entity.get("baseline_days", 4), snap["sample_days"])
            _acc_add_snapshot(entity["base"], snap)
    else:
        # 多日：目标期与紧邻等长上一周期分别聚合（table_count 按天数累加，翻台率口径与单日一致）
        for row in _fetch_period_rows(db, start, end, store_ids):
            add_row(row, "agg")
        prev_start, prev_end = get_prev_period(start, end)
        for row in _fetch_period_rows(db, prev_start, prev_end, store_ids):
            add_row(row, "base")

    result: list[dict] = []
    for e in entities.values():
        target_snap = _acc_snapshot(e["agg"])
        base_snap = _acc_snapshot(e["base"])
        if target_snap is None:
            continue
        e["target"] = target_snap
        e["baseline"] = base_snap
        values = {k: target_snap.get(k) for k in BASE_METRICS}
        e["values"] = values
        e["chg"] = compute_changes(target_snap, base_snap) if base_snap else {}
        e["metrics"] = {**values, **e["chg"]}
        result.append(e)
    return result


def _rank_rows_by_metric(entities: list[dict], parsed: dict) -> tuple[list[dict], dict]:
    """对实体按条件过滤 + 排序。返回 (排序后实体, 附加信息)。"""
    primary = parsed["metrics"][0]
    condition = parsed.get("condition")
    filtered = entities
    condition_metric = None
    if condition:
        condition_metric = condition["metric"]
        filtered = [e for e in entities if matches_threshold(e["metrics"].get(condition_metric), condition["op"], condition["value"])]
    rank_key: str
    if parsed.get("rank_by") == "change" or (condition_metric and condition_metric.endswith("_chg")):
        rank_key = CHG_KEY_BY_METRIC.get(primary, "revenue_chg")
        filtered = [e for e in filtered if e["metrics"].get(rank_key) is not None]
        sort_asc = parsed.get("sort", "asc") == "asc"
    else:
        rank_key = primary
        sort_asc = parsed.get("sort", "desc") == "asc"

    def key_func(e: dict):
        v = e["metrics"].get(rank_key)
        if v is None:
            v = e["metrics"].get(primary)
        return v if v is not None else float("-inf")

    filtered.sort(key=key_func, reverse=not sort_asc)
    return filtered, {"rank_key": rank_key, "rank_label": _metric_label(rank_key), "condition_metric": condition_metric}


def _table_columns_for_metrics(metrics: list[str], have_baseline: bool, first_col: tuple[str, str]) -> list[dict]:
    cols = [{"key": first_col[0], "label": first_col[1]}]
    for m in metrics:
        cols.append({"key": m, "label": _metric_label(m)})
        if have_baseline:
            chg_key = CHG_KEY_BY_METRIC.get(m, m + "_chg")
            cols.append({"key": chg_key, "label": _metric_label(m) + "变化"})
    return cols


def _row_for_metrics(entity: dict, metrics: list[str], have_baseline: bool, first: dict) -> dict:
    row = dict(first)
    for m in metrics:
        row[m] = _fmt_metric(m, entity["metrics"].get(m), exact=True)
        if have_baseline:
            chg_key = CHG_KEY_BY_METRIC.get(m, m + "_chg")
            raw_chg = entity["metrics"].get(chg_key)
            if m == "waste_rate":
                row[chg_key] = fmt_pp(raw_chg)
            else:
                row[chg_key] = fmt_pct(raw_chg)
    return row


def _rank_candidates(db, stores, day, parsed):
    """单日原值排名先选候选店，保留下一名检查并列。复杂条件仍按完整范围计算。"""
    key = parsed["metrics"][0]
    limit = parsed["limit"]
    if (key not in ("revenue", "orders", "traffic") or parsed.get("condition")
            or parsed.get("rank_by") != "value" or len(stores) <= limit + 1):
        return stores
    metric = getattr(DailyMetric, key)
    order = metric.asc() if parsed["sort"] == "asc" else metric.desc()
    rows = db.execute(select(DailyMetric.store_id, metric).where(
        DailyMetric.biz_date == day, DailyMetric.store_id.in_([s.id for s in stores])
    ).order_by(order, DailyMetric.store_id).limit(limit + 1)).all()
    # 排名边界或内部并列时沿用原有稳定排序，避免改变并列门店的展示顺序。
    if len(rows) <= limit or len({round(row[1], 2) for row in rows}) != len(rows):
        return stores
    selected = {row[0] for row in rows}
    return [s for s in stores if s.id in selected]


def _rank_quality(stores, entities, change):
    if len(entities) != len(stores):
        return "部分门店当日数据缺失，请补同步后再比较。"
    if any(s.status in ("停业", "暂停营业", "已停业", "闭店", "休业") for s in stores):
        return "范围内有停业门店，请先确认可比门店范围。"
    if change and any(e.get("baseline_days", 0) < 4 for e in entities):
        return "部分门店缺少前 4 个同星期营业日记录，暂不计算降幅排名。"
    if all(e["target"]["revenue"] == e["target"]["orders"] == e["target"]["traffic"] == 0 for e in entities):
        return "所有门店销售与客流均为零，请先核实营业状态和数据同步。"


def _exec_rank(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    start = date.fromisoformat(parsed["date_range"]["start"])
    end = date.fromisoformat(parsed["date_range"]["end"])
    primary = parsed["metrics"][0]
    metrics = parsed["metrics"][:3]
    time_label = parsed["date_range"]["label"]

    if not stores:
        return {"answer_md": "当前筛选条件下没有可统计的门店，请调整区域/城市/店型或时间范围后重试。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    candidates = _rank_candidates(db, stores, start, parsed) if start == end else stores
    entities = _build_entities(db, candidates, start, end, "store")
    if candidates is not stores and (len(entities) != len(candidates) or not any(e["baseline"] for e in entities)):
        entities = _build_entities(db, stores, start, end, "store")
    if start == end:
        change = parsed.get("rank_by")=="change" or (parsed.get("condition") or {}).get("metric","").endswith("_chg")
        if candidates is not stores:
            # TOP-K 之外的门店同样要验证是否有当日记录。
            coverage = db.scalar(select(func.count()).select_from(DailyMetric).where(
                DailyMetric.biz_date==start, DailyMetric.store_id.in_([s.id for s in stores])))
            if coverage != len(stores) or any(s.status != "营业中" for s in stores) or not any(
                    e["target"]["traffic"] or e["target"]["orders"] or e["target"]["revenue"] for e in entities):
                entities = _build_entities(db, stores, start, end, "store")
                candidates = stores
        if reason := _rank_quality(candidates, entities, change):
            return {"hit":False,"answer_md":reason}
    if start != end and (parsed.get("rank_by")=="change" or (parsed.get("condition") or {}).get("metric","").endswith("_chg")):
        days = (end - start).days + 1
        if len(entities) != len(stores) or any(
                e["agg"]["n"] != days or e["base"]["n"] != days for e in entities):
            return {"hit": False, "answer_md": "本期或上一周期门店数据不完整，无法计算同口径降幅排名。"}
    ranked, info = _rank_rows_by_metric(entities, parsed)
    rank_key = info["rank_key"]
    limit = parsed["limit"]
    top = ranked[:limit]
    have_baseline = any(e["baseline"] for e in entities)

    # 关联单日诊断结果（问数 → 诊断联动）
    diag_map: dict[str, dict] = {}
    if start == end and top:
        recs = list(db.scalars(select(DiagnosisRecord).where(
            DiagnosisRecord.biz_date == start,
            DiagnosisRecord.store_id.in_([e["key"] for e in top]),
        )).all())
        rank_sev = diag_service.SEVERITY_ORDER
        for r in recs:
            cur = diag_map.get(r.store_id)
            if cur is None or rank_sev.get(r.severity, 0) > rank_sev.get(cur["severity"], 0):
                diag_map[r.store_id] = {"severity": r.severity, "cause_category": r.cause_category, "rule_name": r.rule_name}

    if not top:
        cond = parsed.get("condition")
        cond_text = _condition_text(cond)
        answer = f"**{time_label}** 在「{_filter_desc(parsed['filters'], len(stores))}」范围内，没有门店满足筛选条件{cond_text}。共扫描 {len(stores)} 家门店、命中 {len(ranked)} 家。"
        return {"answer_md": answer, "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    # 表格与图表
    columns = _table_columns_for_metrics(metrics, have_baseline, ("store", "门店"))
    columns.insert(1, {"key": "region", "label": "区域"})
    columns.insert(2, {"key": "format", "label": "店型"})
    if diag_map:
        columns.append({"key": "diagnosis", "label": "智能诊断"})
    rows = []
    for idx, e in enumerate(top, start=1):
        store = next(s for s in stores if s.id == e["key"])
        first = {"rank": str(idx), "store": store.name, "region": f"{store.region}·{store.city}", "format": store.store_format}
        row = _row_for_metrics(e, metrics, have_baseline, first)
        if diag_map:
            d = diag_map.get(store.id)
            row["diagnosis"] = f"{d['cause_category']}（{d['severity']}）" if d else "—"
        rows.append(row)

    names = [e["label"] for e in top]
    if rank_key.endswith("_chg"):
        values = [e["metrics"].get(rank_key) or 0 for e in top]
        colors = charts.change_colors(values)
        unit = "%"
        chart_title = f"{time_label}{_metric_label(rank_key)}（{'升序' if parsed['sort'] == 'asc' else '降序'} TOP{len(top)}）"
    else:
        values = [e["metrics"].get(primary) or 0 for e in top]
        colors = [charts.PALETTE[0]] * len(top)
        unit = _metric_unit(primary)
        chart_title = f"{time_label}{_metric_label(primary)}（{'最低' if parsed['sort'] == 'asc' else '最高'} {len(top)} 家门店）"
    chart = charts.horizontal_bar_option(chart_title, names, values, colors, unit)

    # 文字解读
    scope_desc = _filter_desc(parsed["filters"], len(stores))
    cond = parsed.get("condition")
    order_word = "升序" if parsed["sort"] == "asc" else "降序"
    lines: list[str] = []
    lines.append(f"**{time_label}（{scope_desc}）** 共统计 **{len(stores)}** 家门店" + (f"，其中 **{len(ranked)}** 家满足筛选条件" if cond else "") + f"，以下为按{_metric_label(rank_key)}{order_word}排列的 **TOP{len(top)}**：")
    lines.append("")
    for idx, e in enumerate(top, start=1):
        store = next(s for s in stores if s.id == e["key"])
        parts = [f"{_metric_label(primary)} **{_fmt_metric(primary, e['metrics'].get(primary), exact=True)}**"]
        if have_baseline:
            chg_val = e["metrics"].get(CHG_KEY_BY_METRIC.get(primary, primary + "_chg"))
            parts[0] += f"（较基线 **{fmt_pct(chg_val)}**）"
        for m in metrics[1:]:
            txt = f"{_metric_label(m)} {_fmt_metric(m, e['metrics'].get(m))}"
            if have_baseline:
                txt += f"（{fmt_pct(e['metrics'].get(CHG_KEY_BY_METRIC.get(m, m + '_chg')))}）"
            parts.append(txt)
        line = f"{idx}. **{store.name}**（{store.region}·{store.city}·{store.store_format}）：" + "，".join(parts)
        d = diag_map.get(store.id)
        if d:
            line += f"；命中诊断 **{d['rule_name']}**（{d['severity']}）"
        lines.append(line)
    lines.append("")
    negative = sum(1 for e in top if (e["metrics"].get(CHG_KEY_BY_METRIC.get(primary, "revenue_chg")) or 0) < 0)
    diag_count = len(diag_map)
    if have_baseline:
        if start == end:
            baseline_label = "前四个同星期营业日均值"
        else:
            prev_start, prev_end = get_prev_period(start, end)
            baseline_label = f"上一周期（{prev_start} 至 {prev_end}）"
        tail = f"TOP{len(top)} 中有 **{negative}** 家{_metric_label(primary)}低于{baseline_label}"
        if diag_count:
            causes = {}
            for d in diag_map.values():
                causes[d["cause_category"]] = causes.get(d["cause_category"], 0) + 1
            cause_text = "、".join(f"{k} {v} 家" for k, v in sorted(causes.items(), key=lambda x: -x[1]))
            tail += f"，**{diag_count}** 家已命中异常诊断规则（{cause_text}），可前往「异常诊断」查看证据与处置建议"
        lines.append(tail + "。")
    answer_md = "\n".join(lines)

    facts = {
        "time": time_label, "scope": scope_desc, "rank_label": info["rank_label"], "rank_key": rank_key,
        "unique_first": len(ranked) == 1 or ranked[0]["metrics"][rank_key] != ranked[1]["metrics"][rank_key],
        "top": [
            {
                "store_id": e["key"],
                "store": next(s for s in stores if s.id == e["key"]).name,
                "values": {m: round(e["metrics"].get(m) or 0, 2) for m in metrics},
                "changes": {CHG_KEY_BY_METRIC.get(m, m + "_chg"): e["metrics"].get(CHG_KEY_BY_METRIC.get(m, m + "_chg")) for m in metrics} if have_baseline else {},
                "diagnosis": diag_map.get(e["key"], {}).get("cause_category"),
            }
            for e in top
        ],
    }
    phrase = _date_phrase(start, end, data_end)
    suggestions = [
        {"label": f"按区域对比{_metric_label(primary)}", "type": "ask", "query": f"{phrase}各区域{_metric_label(primary)}对比"},
        {"label": f"看{_metric_label(primary)}变化最大的门店", "type": "ask", "query": f"{phrase}的{_metric_label(primary)}下滑最多的是哪几家店"} if start == end else {"label": f"看近30天{_metric_label(primary)}趋势", "type": "ask", "query": f"近30天{_metric_label(primary)}趋势"},
        {"label": "查看异常诊断", "type": "nav", "value": "diagnosis"},
    ]
    return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}


def _exec_compare(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    from datetime import date as _date

    start = _date.fromisoformat(parsed["date_range"]["start"])
    end = _date.fromisoformat(parsed["date_range"]["end"])
    dimension = parsed["dimension"]
    dim_label = {"region": "区域", "city": "城市", "format": "店型"}.get(dimension, "区域")
    metrics = parsed["metrics"][:3]
    primary = metrics[0]
    time_label = parsed["date_range"]["label"]

    if not stores:
        return {"answer_md": "当前筛选条件下没有可统计的门店，请调整查询范围后重试。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    entities = _build_entities(db, stores, start, end, dimension)
    ranked, info = _rank_rows_by_metric(entities, {**parsed, "rank_by": "change" if (parsed.get("condition") or {}).get("metric", "").endswith("_chg") else "value", "sort": parsed.get("sort", "desc")})
    if parsed.get("condition") and str(parsed["condition"]["metric"]).endswith("_chg"):
        ranked.sort(key=lambda e: e["metrics"].get(parsed["condition"]["metric"]) or 0)
    elif not parsed.get("condition"):
        ranked.sort(key=lambda e: e["metrics"].get(primary) or 0, reverse=True)

    if not ranked:
        cond = parsed.get("condition")
        cond_text = _condition_text(cond)
        return {"answer_md": f"{time_label}「{_filter_desc(parsed['filters'], len(stores))}」按{dim_label}对比：没有分组满足条件{cond_text}。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    have_baseline = any(e["baseline"] for e in ranked)
    # 图表：主指标数值（若按变化筛选则展示变化率）
    show_change = bool(parsed.get("condition") and str(parsed["condition"]["metric"]).endswith("_chg"))
    cats = [e["label"] for e in ranked]
    if show_change:
        chg_key = CHG_KEY_BY_METRIC.get(primary, "revenue_chg")
        values = [round(e["metrics"].get(chg_key) or 0, 1) for e in ranked]
        chart = charts.vertical_bar_option(
            f"{time_label}{dim_label}{_metric_label(primary)}变化（对比基线）", cats,
            [{"name": _metric_label(chg_key) + "(%)", "data": values, "color": charts.PALETTE[1]}], "%",
            rotate=30 if len(cats) > 8 else 0,
        )
    else:
        chart = charts.vertical_bar_option(
            f"{time_label}各{dim_label}{_metric_label(primary)}对比", cats,
            [{"name": _metric_label(primary), "data": [round(e["metrics"].get(primary) or 0, 1) for e in ranked], "color": charts.PALETTE[0]}],
            _metric_unit(primary), rotate=30 if len(cats) > 8 else 0,
        )

    columns = _table_columns_for_metrics(metrics, have_baseline, (dimension, dim_label))
    rows = []
    for e in ranked[:30]:
        first = {dimension: e["label"]}
        rows.append(_row_for_metrics(e, metrics, have_baseline, first))

    # 解读
    lines = [f"**{time_label}** 按**{dim_label}**对比{('、'.join(_metric_label(m) for m in metrics))}（统计 {len(stores)} 家门店，对比{'同星期基线' if start == end else '上一周期'}）：", ""]
    sorted_by_value = sorted(ranked, key=lambda e: e["metrics"].get(primary) or 0, reverse=True)
    top_e, low_e = sorted_by_value[0], sorted_by_value[-1]
    def desc(e: dict) -> str:
        txt = f"{_metric_label(primary)} **{_fmt_metric(primary, e['metrics'].get(primary), exact=True)}**"
        if have_baseline:
            txt += f"（{fmt_pct(e['metrics'].get(CHG_KEY_BY_METRIC.get(primary, primary + '_chg')))}）"
        return txt
    lines.append(f"- **最高**：**{top_e['label']}** {desc(top_e)}；**最低**：**{low_e['label']}** {desc(low_e)}。")
    if len(metrics) > 1:
        for m in metrics[1:]:
            ordered = sorted(ranked, key=lambda e: e["metrics"].get(m) or 0, reverse=True)
            lines.append(f"- **{_metric_label(m)}**：最高 **{ordered[0]['label']}** {_fmt_metric(m, ordered[0]['metrics'].get(m))}，最低 **{ordered[-1]['label']}** {_fmt_metric(m, ordered[-1]['metrics'].get(m))}。")
    if have_baseline:
        by_chg = sorted([e for e in ranked if e["metrics"].get(CHG_KEY_BY_METRIC.get(primary, "revenue_chg")) is not None], key=lambda e: e["metrics"].get(CHG_KEY_BY_METRIC.get(primary, "revenue_chg")))
        if by_chg:
            worst, best = by_chg[0], by_chg[-1]
            chg_key = CHG_KEY_BY_METRIC.get(primary, "revenue_chg")
            lines.append(f"- **变化**：**{worst['label']}** 降幅最大（{fmt_pct(worst['metrics'].get(chg_key))}），**{best['label']}** 表现最好（{fmt_pct(best['metrics'].get(chg_key))}）；{len(by_chg)} 个{dim_label}中 {sum(1 for e in by_chg if (e['metrics'].get(chg_key) or 0) < 0)} 个同比下降。")
    answer_md = "\n".join(lines)

    phrase = _date_phrase(start, end, data_end)
    suggestions = []
    if dimension == "region":
        top_name = top_e["label"]
        suggestions.append({"label": f"下钻：{top_name}各城市{_metric_label(primary)}对比", "type": "ask", "query": f"{phrase}{top_name}各城市{_metric_label(primary)}对比"})
        suggestions.append({"label": f"看{top_name}下滑最多的门店", "type": "ask", "query": f"{phrase}{top_name}{_metric_label(primary)}下滑最多的是哪几家店"})
    elif dimension == "city":
        suggestions.append({"label": f"看{top_e['label']}各门店{_metric_label(primary)}排名", "type": "ask", "query": f"{phrase}{top_e['label']}{_metric_label(primary)}最低的是哪几家店"})
    elif dimension == "format":
        suggestions.append({"label": f"看{top_e['label']}各区域{_metric_label(primary)}对比", "type": "ask", "query": f"{phrase}{top_e['label']}各区域{_metric_label(primary)}对比"})
    suggestions.append({"label": "查看异常诊断", "type": "nav", "value": "diagnosis"})

    facts = {
        "time": time_label, "dimension": dim_label,
        "groups": [{"name": e["label"], "value": round(e["metrics"].get(primary) or 0, 2), "chg": e["metrics"].get(CHG_KEY_BY_METRIC.get(primary, "revenue_chg"))} for e in sorted_by_value],
        "condition": parsed.get("condition"),
    }
    return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}


def _exec_trend(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    from datetime import date as _date

    start = _date.fromisoformat(parsed["date_range"]["start"])
    end = _date.fromisoformat(parsed["date_range"]["end"])
    metrics = parsed["metrics"][:3]
    primary = metrics[0]
    time_label = parsed["date_range"]["label"]

    if not stores or start > end:
        return {"answer_md": "没有可统计的门店或时间范围无效，请调整后重试。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    store_ids = [s.id for s in stores]
    rows = _fetch_period_rows(db, start, end, store_ids)
    by_date: dict[str, dict] = {}
    days = (end - start).days + 1
    date_list = [start + timedelta(days=i) for i in range(min(days, 120))]
    for d in date_list:
        by_date[d.isoformat()] = {"agg": _acc(), "table_count": sum(s.table_count for s in stores)}

    for r in rows:
        slot = by_date.get(r.biz_date.isoformat())
        if slot is None:
            continue
        a = slot["agg"]
        a["revenue"] += float(r.revenue)
        a["orders"] += int(r.orders)
        a["traffic"] += int(r.traffic)
        a["waste_cost"] += float(r.waste_cost)
        a["table_count"] += 0  # 日均桌数按范围门店桌数合计，下面派生时单独处理
        a["n"] += 1

    table_count_total = sum(s.table_count for s in stores)
    x_labels = [d.strftime("%m-%d") for d in date_list]
    daily: list[dict] = []
    for d in date_list:
        slot = by_date[d.isoformat()]
        a = slot["agg"]
        snap = derive_metrics(revenue=a["revenue"], orders=a["orders"], traffic=a["traffic"], waste_cost=a["waste_cost"], table_count=table_count_total) if a["n"] > 0 else None
        daily.append({"date": d, "snap": snap})

    series: list[dict] = []
    for i, m in enumerate(metrics):
        # 第一个指标占主轴，其余指标放副轴，避免量纲差异导致曲线被压扁
        axis = 0 if i == 0 else 1
        data = [round((item["snap"] or {}).get(m) or 0, 2) for item in daily]
        series.append({
            "name": f"{_metric_label(m)}({_metric_unit(m)})", "type": "line", "data": data, "axis": axis,
            "color": charts.PALETTE[i % len(charts.PALETTE)], "area": i == 0,
        })
    y_names = (_metric_unit(primary), _metric_unit(metrics[1]) if len(metrics) > 1 else "")
    chart = charts.line_option(f"{time_label}{_metric_label(primary)}走势", x_labels, series, y_names)

    columns = [{"key": "date", "label": "日期"}, {"key": "weekday", "label": "星期"}]
    for m in metrics:
        columns.append({"key": m, "label": _metric_label(m)})
    rows_table = []
    for item in daily:
        snap = item["snap"]
        row = {"date": item["date"].strftime("%m-%d"), "weekday": weekday_cn(item["date"])}
        for m in metrics:
            row[m] = _fmt_metric(m, (snap or {}).get(m), exact=True) if snap else "—"
        rows_table.append(row)

    # 汇总与对比上一周期
    total_acc = _acc()
    for r in rows:
        store = next(s for s in stores if s.id == r.store_id)
        _acc_add_row(total_acc, r, store.table_count)
    total_snap = _acc_snapshot(total_acc)

    prev_start, prev_end = get_prev_period(start, end)
    prev_rows = _fetch_period_rows(db, prev_start, prev_end, store_ids)
    prev_acc = _acc()
    for r in prev_rows:
        store = next(s for s in stores if s.id == r.store_id)
        _acc_add_row(prev_acc, r, store.table_count)
    prev_snap = _acc_snapshot(prev_acc)
    chg = compute_changes(total_snap, prev_snap) if total_snap and prev_snap else {}

    if total_snap is None:
        return {"answer_md": f"{time_label}（{start.isoformat()} ~ {end.isoformat()}）在「{_filter_desc(parsed['filters'], len(stores))}」范围内没有经营数据。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    valid_days = [item for item in daily if item["snap"] is not None]
    peak_day = max(valid_days, key=lambda item: item["snap"].get(primary) or 0)
    low_day = min(valid_days, key=lambda item: item["snap"].get(primary) or 0)
    chg_key = CHG_KEY_BY_METRIC.get(primary, "revenue_chg")
    lines = [
        f"**{time_label}（{start.isoformat()} ~ {end.isoformat()}，{_filter_desc(parsed['filters'], len(stores))}）** 经营走势：",
        "",
        f"- 累计{_metric_label(primary)} **{_fmt_metric(primary, total_snap.get(primary), exact=True)}**"
        + (f"，较上一周期（{prev_start.month}月{prev_start.day}日–{prev_end.month}月{prev_end.day}日）**{fmt_pct(chg.get(chg_key))}**" if chg else "")
        + "。",
        f"- 合计订单 **{fmt_int(total_snap['orders'])}** 单、客流 **{fmt_int(total_snap['traffic'])}** 人，客单价 **¥{total_snap['avg_ticket']:.1f}**、翻台率 **{total_snap['table_turnover']:.2f}**、转化率 **{total_snap['conversion_rate']:.1f}%**。",
        f"- {_metric_label(primary)}最高出现在 **{peak_day['date'].month}月{peak_day['date'].day}日（{weekday_cn(peak_day['date'])}）**（{_fmt_metric(primary, peak_day['snap'].get(primary), exact=True)}），最低为 **{low_day['date'].month}月{low_day['date'].day}日（{weekday_cn(low_day['date'])}）**（{_fmt_metric(primary, low_day['snap'].get(primary), exact=True)}）。",
    ]
    if len(metrics) > 1:
        for m in metrics[1:]:
            lines.append(f"- {_metric_label(m)}区间均值约 **{_fmt_metric(m, sum((item['snap'] or {}).get(m) or 0 for item in valid_days) / max(len(valid_days), 1))}**。")
    answer_md = "\n".join(lines)

    phrase = _date_phrase(start, end, data_end)
    suggestions = [
        {"label": f"按区域拆解{time_label}{_metric_label(primary)}", "type": "ask", "query": f"{time_label}各区域{_metric_label(primary)}对比"},
        {"label": f"{time_label}下滑最多的门店", "type": "ask", "query": f"近7天{_metric_label(primary)}下滑最多的是哪几家店"},
        {"label": "生成经营复盘", "type": "nav", "value": "review"},
    ]
    facts = {
        "time": time_label, "start": start.isoformat(), "end": end.isoformat(),
        "total": {k: round(total_snap.get(k) or 0, 2) for k in BASE_METRICS},
        "changes": chg,
        "peak_day": {"date": peak_day["date"].isoformat(), "value": peak_day["snap"].get(primary)},
        "low_day": {"date": low_day["date"].isoformat(), "value": low_day["snap"].get(primary)},
    }
    return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows_table}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}


def _exec_summary(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    from datetime import date as _date

    start = _date.fromisoformat(parsed["date_range"]["start"])
    end = _date.fromisoformat(parsed["date_range"]["end"])
    time_label = parsed["date_range"]["label"]
    if not stores:
        return {"answer_md": "当前筛选条件下没有可统计的门店，请调整查询范围后重试。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    store_map = {s.id: s for s in stores}
    store_ids = list(store_map)
    single_day = start == end
    if single_day:
        rows = list(get_metrics_for_date(db, start, store_ids).values())
        baseline_map, base_dates = get_baseline_same_weekday(db, start, store_ids=store_ids, store_map=store_map)
        target_acc = _acc()
        for r in rows:
            st = store_map[r.store_id]
            _acc_add_row(target_acc, r, st.table_count)
        base_acc = _acc()
        for snap in baseline_map.values():
            _acc_add_snapshot(base_acc, snap)
        target_snap = _acc_snapshot(target_acc)
        base_snap = _acc_snapshot(base_acc)
    else:
        rows = _fetch_period_rows(db, start, end, store_ids)
        target_acc = _acc()
        for r in rows:
            st = store_map[r.store_id]
            _acc_add_row(target_acc, r, st.table_count)
        prev_start, prev_end = get_prev_period(start, end)
        prev_rows = _fetch_period_rows(db, prev_start, prev_end, store_ids)
        base_acc = _acc()
        for r in prev_rows:
            st = store_map[r.store_id]
            _acc_add_row(base_acc, r, st.table_count)
        target_snap = _acc_snapshot(target_acc)
        base_snap = _acc_snapshot(base_acc)

    if target_snap and target_acc["n"] != len(stores) * ((end-start).days+1):
        return {"hit":False,"answer_md":"所选范围的门店营业日数据不完整，请先补同步后再汇总。"}
    incomplete = single_day and (len(baseline_map)!=len(stores) or any(
        snap["sample_days"] < 4 for snap in baseline_map.values()))
    if not single_day and base_acc["n"] != target_acc["n"]:
        incomplete = True
    if incomplete:
        base_snap = None
    if target_snap is None:
        return {"answer_md": f"{time_label}「{_filter_desc(parsed['filters'], len(stores))}」没有找到经营数据。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}

    chg = compute_changes(target_snap, base_snap) if base_snap else {}
    baseline_label = "同星期基线" if single_day else "上一周期"
    if incomplete:
        baseline_label = "历史不足四周，暂不比较" if single_day else "上期数据不全，暂不比较"

    ticket = f"¥{target_snap['avg_ticket']:.1f}" if target_snap["orders"] else "无法计算（无订单）"
    if not target_snap["orders"] or (base_snap and not base_snap["orders"]):
        chg["ticket_chg"] = None

    # 指标表
    columns = [{"key": "metric", "label": "指标"}, {"key": "value", "label": "本期"}, {"key": "baseline", "label": baseline_label}, {"key": "change", "label": "变化"}]
    rows_table = []
    for m in BASE_METRICS:
        chg_key = CHG_KEY_BY_METRIC.get(m, m + "_chg")
        raw_chg = chg.get(chg_key)
        rows_table.append({
            "metric": _metric_label(m),
            "value": "—" if m == "avg_ticket" and not target_snap["orders"] else _fmt_metric(m, target_snap.get(m), exact=True),
            "baseline": _fmt_metric(m, base_snap.get(m), exact=True) if base_snap and (m != "avg_ticket" or base_snap["orders"]) else "—",
            "change": fmt_pp(raw_chg) if m == "waste_rate" else fmt_pct(raw_chg),
        })

    store_specific = len(stores) == 1 and (parsed["dimension"] == "store" or len(parsed["filters"].get("store_ids", [])) == 1)
    title_store = stores[0].name if store_specific else _filter_desc(parsed["filters"], len(stores))

    # 图表：单店→指标变化横向条形；多店→近 14 天趋势
    chart = None
    if single_day:
        change_items = [
            ("营业额", chg.get("revenue_chg")), ("客流", chg.get("traffic_chg")), ("订单量", chg.get("orders_chg")),
            ("客单价", chg.get("ticket_chg")), ("翻台率", chg.get("turnover_chg")), ("转化率", chg.get("conversion_chg")),
            ("损耗率(pp)", chg.get("waste_rate_diff")),
        ]
        if base_snap and any(v is not None for _, v in change_items):
            if not target_snap["orders"] or (base_snap and not base_snap["orders"]):
                change_items = [(name, val) for name, val in change_items if name != "客单价"]
            names = [n for n, _ in change_items]
            values = [v or 0 for _, v in change_items]
            colors = charts.change_colors(values)
            chart = charts.horizontal_bar_option(f"{time_label}{title_store}关键指标较{baseline_label}", names, values, colors, "% / pp")
    if chart is None:
        trend_start = (end - timedelta(days=13)) if single_day else start
        trend_rows = _fetch_period_rows(db, trend_start, end, store_ids)
        buckets: dict[str, dict] = {}
        for i in range((end - trend_start).days + 1):
            d = trend_start + timedelta(days=i)
            buckets[d.isoformat()] = {"rev": 0.0, "ord": 0, "tra": 0, "wc": 0.0, "n": 0}
        for r in trend_rows:
            b = buckets.get(r.biz_date.isoformat())
            if b:
                b["rev"] += float(r.revenue); b["ord"] += int(r.orders); b["tra"] += int(r.traffic); b["wc"] += float(r.waste_cost); b["n"] += 1
        x = [k[5:] for k in buckets]
        rev_data = [round(v["rev"], 0) for v in buckets.values()]
        tra_data = [v["tra"] for v in buckets.values()]
        chart = charts.line_option(
            f"{title_store}近{(end - trend_start).days + 1}天营业额与客流",
            x,
            [
                {"name": "营业额(元)", "type": "bar", "data": rev_data, "axis": 0, "color": charts.PALETTE[0]},
                {"name": "客流(人)", "type": "line", "data": tra_data, "axis": 1, "color": charts.PALETTE[1]},
            ],
            ("营业额(元)", "客流(人)"),
        )

    # 解读
    lines: list[str] = []
    if store_specific:
        st = stores[0]
        lines.append(f"**{st.name}**（{st.region}·{st.city}·{st.store_format}，店长 {st.manager_name}）**{time_label}** 经营概况（对比{baseline_label}）：")
        lines.append("")
        lines.append(f"- 营业额 **{fmt_money_exact(target_snap['revenue'])}**（{fmt_pct(chg.get('revenue_chg'))}），订单 **{fmt_int(target_snap['orders'])}** 单（{fmt_pct(chg.get('orders_chg'))}），客流 **{fmt_int(target_snap['traffic'])}** 人（{fmt_pct(chg.get('traffic_chg'))}）。")
        lines.append(f"- 客单价 **{ticket}**（{fmt_pct(chg.get('ticket_chg'))}），翻台率 **{target_snap['table_turnover']:.2f}**（{fmt_pct(chg.get('turnover_chg'))}），成交转化率 **{target_snap['conversion_rate']:.1f}%**（{fmt_pct(chg.get('conversion_chg'))}），损耗率 **{target_snap['waste_rate']:.1f}%**（{fmt_pp(chg.get('waste_rate_diff'))}）。")
        # 结合诊断规则解释
        if single_day:
            result = diag_service.evaluate_store(db, st, start, baseline_map={st.id: base_snap} if base_snap else {})
            if result["matched"]:
                main = result["matched"][0]
                lines.append(f"- **异常诊断**：命中「**{main['rule_name']}**」（{main['severity']}）——{main['rule_name']}：{main['cause_category']}。{main['suggestion'].split('；')[0]}。")
            elif base_snap:
                lines.append("- **异常诊断**：未命中异常规则，各项指标处于正常波动区间。")
        lines.append("")
        lines.append("> 可以继续追问「为什么」来定位主因，或前往「排班备货」生成人手与采购建议。")
        answer_md = "\n".join(lines)
        phrase = _date_phrase(start, end, data_end)
        suggestions = [
            {"label": f"为什么{st.name}{time_label}营业额变化？", "type": "ask", "query": f"{phrase}{st.name}为什么营业额{('下降' if (chg.get('revenue_chg') or 0) < 0 else '变化')}"},
            {"label": "生成排班与备货建议", "type": "nav", "value": "schedule"},
            {"label": "查看本店异常诊断", "type": "nav", "value": "diagnosis"},
        ]
    else:
        lines.append(f"**{time_label}**「{title_store}」共 {len(stores)} 家门店经营概况（对比{baseline_label}）：")
        lines.append("")
        lines.append(f"- 营业额 **{fmt_money_exact(target_snap['revenue'])}**（{fmt_pct(chg.get('revenue_chg'))}），订单 **{fmt_int(target_snap['orders'])}** 单（{fmt_pct(chg.get('orders_chg'))}），客流 **{fmt_int(target_snap['traffic'])}** 人（{fmt_pct(chg.get('traffic_chg'))}）。")
        lines.append(f"- 客单价 **{ticket}**（{fmt_pct(chg.get('ticket_chg'))}），翻台率 **{target_snap['table_turnover']:.2f}**（{fmt_pct(chg.get('turnover_chg'))}），损耗率 **{target_snap['waste_rate']:.1f}%**（{fmt_pp(chg.get('waste_rate_diff'))}）。")
        if single_day:
            records = list(db.scalars(select(DiagnosisRecord).where(DiagnosisRecord.biz_date == start, DiagnosisRecord.store_id.in_(store_ids))).all())
            if records:
                flagged = {r.store_id for r in records}
                causes: dict[str, int] = {}
                for r in records:
                    causes[r.cause_category] = causes.get(r.cause_category, 0) + 1
                top_causes = "、".join(f"{k} {v} 条" for k, v in sorted(causes.items(), key=lambda x: -x[1])[:3])
                lines.append(f"- **异常诊断**：扫描 {len(stores)} 家门店，**{len(flagged)}** 家命中异常规则，主要异动为 {top_causes}；建议优先查看高风险门店并确认处置。")
        lines.append("")
        lines.append("> 可继续按门店/区域/城市/店型提问下钻，例如“昨天营业额下降超过 20% 的门店有哪些”。")
        answer_md = "\n".join(lines)
        phrase = _date_phrase(start, end, data_end)
        suggestions = [
            {"label": f"看{time_label}营业额下滑最多的门店", "type": "ask", "query": f"{phrase}营业额下滑最多的是哪几家店"},
            {"label": f"按区域对比{time_label}营业额", "type": "ask", "query": f"{phrase}各区域营业额和客单价对比"},
            {"label": "查看异常诊断", "type": "nav", "value": "diagnosis"},
        ]

    facts = {
        "time": time_label, "scope": title_store, "is_single_store": store_specific,
        "target": {k: round(target_snap.get(k) or 0, 2) for k in BASE_METRICS},
        "baseline": {k: round(base_snap.get(k) or 0, 2) for k in BASE_METRICS} if base_snap else None,
        "changes": {k: v for k, v in chg.items() if v is not None},
    }
    return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows_table}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}


# =====================================================================
# 执行器：诊断解释 / 排班 / 知识
# =====================================================================
def _default_suggestions(parsed: dict, data_end: date) -> list[dict]:
    phrase = _date_phrase(date.fromisoformat(parsed["date_range"]["start"]), date.fromisoformat(parsed["date_range"]["end"]), data_end) or "昨天"
    return [
        {"label": f"看{phrase}整体经营概况", "type": "ask", "query": f"{phrase}经营情况怎么样"},
        {"label": "查看异常诊断", "type": "nav", "value": "diagnosis"},
        {"label": "生成经营复盘", "type": "nav", "value": "review"},
    ]


def _diff_columns_and_rows(target: dict, baseline: dict | None, changes: dict) -> tuple[list[dict], list[dict]]:
    columns = [{"key": "metric", "label": "指标"}, {"key": "value", "label": "当日值"}, {"key": "baseline", "label": "同星期基线"}, {"key": "change", "label": "变化"}]
    rows = []
    for m in BASE_METRICS:
        chg_key = CHG_KEY_BY_METRIC.get(m, m + "_chg")
        rows.append({
            "metric": _metric_label(m),
            "value": _fmt_metric(m, target.get(m), exact=True),
            "baseline": _fmt_metric(m, (baseline or {}).get(m), exact=True) if baseline else "—",
            "change": fmt_pp(changes.get(chg_key)) if m == "waste_rate" else fmt_pct(changes.get(chg_key)),
        })
    return columns, rows


def _change_chart(title: str, changes: dict) -> dict:
    items = [
        ("营业额", changes.get("revenue_chg")), ("客流", changes.get("traffic_chg")), ("订单量", changes.get("orders_chg")),
        ("客单价", changes.get("ticket_chg")), ("翻台率", changes.get("turnover_chg")), ("转化率", changes.get("conversion_chg")),
        ("损耗率(pp)", changes.get("waste_rate_diff")),
    ]
    names = [n for n, _ in items]
    values = [v or 0 for _, v in items]
    colors = charts.change_colors(values)
    return charts.horizontal_bar_option(title, names, values, colors, "% / pp")


def _ranked_diagnosis(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    dr = parsed["date_range"]
    if dr["start"] != dr["end"]:
        return {"answer_md": "单店归因需要指定一天，请提供具体日期。", "hit": False}
    day = date.fromisoformat(dr["end"])
    entities = _build_entities(db, stores, day, day, "store")
    by_change = parsed["rank_by"] == "change"
    if reason := _rank_quality(stores, entities, by_change):
        return {"hit":False, "answer_md":reason}
    if by_change:
        entities = [e for e in entities if (e["metrics"].get("revenue_chg") or 0) < 0]
    ranked, _ = _rank_rows_by_metric(entities, parsed)
    if not ranked:
        return {"answer_md": "没有符合条件的门店，请检查当日数据和对比基线。", "hit": False}
    target = next(st for st in stores if st.id == ranked[0]["key"])
    parsed["filters"]["store_ids"] = [target.id]
    result = _exec_diagnose(db, [target], parsed, data_end)
    label = "营业额降幅最大（按同星期基线降幅）" if by_change else "营业额最低（按实收金额）"
    result["answer_md"] = f"在当前范围内，**{target.name}** {label}。\n\n" + result["answer_md"]
    result["facts"]["selection"] = label
    return result


def _exec_diagnose(db: Session, stores: list[Store], parsed: dict, data_end: date) -> dict:
    from datetime import date as _date

    start = _date.fromisoformat(parsed["date_range"]["start"])
    end = _date.fromisoformat(parsed["date_range"]["end"])
    d = end
    time_label = parsed["date_range"]["label"]
    phrase = _date_phrase(start, end, data_end)

    # 案例 1：定位到具体门店 → 单店归因
    if len(stores) == 1:
        store = stores[0]
        result = diag_service.explain_store(db, store, d)
        target, baseline, changes, matched = result["target"], result["baseline"], result["changes"], result["matched"]
        if target is None:
            return {"answer_md": f"**{store.name}** 在 {d.isoformat()} 没有经营数据，无法诊断。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}
        if store.status in ("停业","暂停营业","已停业","闭店","休业"):
            return {"hit":False,"answer_md":"门店处于停业状态，请先确认营业记录。"}
        if not any(target[k] for k in ("orders","traffic","revenue")):
            return {"hit":False,"answer_md":"当日交易和客流均为零，请先核对营业状态及数据同步。"}
        if not baseline or baseline.get("sample_days", 0) < 4:
            return {"hit":False,"answer_md":"历史不足四个同星期营业日，暂不进行异常归因。"}
        columns, rows = _diff_columns_and_rows(target, baseline, changes)
        chart = _change_chart(f"{store.name}·{d.month}月{d.day}日关键指标较同星期基线", changes)
        lines = [f"**{store.name}**（{store.region}·{store.city}·{store.store_format}）**{_date_phrase(d, d, data_end)}（{d.isoformat()}）** 经营异动诊断：", ""]
        rev_chg = changes.get("revenue_chg")
        lines.append(f"- **结论**：营业额 **{fmt_money_exact(target['revenue'])}**，较同星期基线（前 4 个同星期几均值）**{fmt_pct(rev_chg)}**；客流 **{fmt_pct(changes.get('traffic_chg'))}**、客单价 **{fmt_pct(changes.get('ticket_chg'))}**、转化率 **{fmt_pct(changes.get('conversion_chg'))}**。")
        if matched:
            main = matched[0]
            lines.append(f"- **主因定位**：命中规则「**{main['rule_name']}**」（严重度 **{main['severity']}**）——{main['main_cause']}。")
            if len(matched) > 1:
                lines.append("- **同时命中**：" + "、".join(f"{m['rule_name']}（{m['severity']}）" for m in matched[1:]) + "。")
            lines.append("")
            lines.append(f"**处置建议**：{main['suggestion']}")
        else:
            lines.append("- **主因定位**：未命中任何异常诊断规则，指标波动在阈值范围内。")
            if baseline:
                lines.append(f"- 参考：营业额变化 {fmt_pct(rev_chg)}，未达到营业额下降 15% 的预警阈值；如仍有疑虑，可对比同城同店型门店表现。")
        lines.append("")
        base_dates_text = "、".join(d.isoformat() if hasattr(d, "isoformat") else str(d) for d in result.get("baseline_dates", [])) or "前 4 个同星期几"
        lines.append(f"> 基线日期：{base_dates_text}；规则阈值可在「异常诊断 → 诊断规则」中调整。")
        answer_md = "\n".join(lines)
        suggestions = [
            {"label": "生成排班与备货建议", "type": "nav", "value": "schedule"},
            {"label": "查看该店近7天营业额趋势", "type": "ask", "query": f"近7天{store.name}营业额趋势"},
            {"label": "查看异常诊断列表", "type": "nav", "value": "diagnosis"},
        ]
        facts = {"store_id": store.id, "store": store.name, "date": d.isoformat(), "target": target, "baseline": baseline, "changes": changes, "matched": [{"rule": m["rule_name"], "severity": m["severity"], "cause": m["cause_category"], "suggestion": m["suggestion"]} for m in matched]}
        return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}

    # 案例 2：未定位到单店 → 给出范围诊断摘要
    eff_store_ids = [s.id for s in stores]
    single_region = parsed["filters"]["regions"][0] if len(parsed["filters"].get("regions", [])) == 1 and len(stores) > 1 else None
    summary = diag_service.get_summary(db, d, region=single_region, store_ids=eff_store_ids)
    if summary["flagged_stores"] == 0 and summary["record_count"] == 0:
        # 当日尚未扫描则实时扫描一次（幂等），保证回答有据可依
        diag_service.run_diagnosis(db, d, region=single_region, allowed_ids=eff_store_ids)
        summary = diag_service.get_summary(db, d, region=single_region, store_ids=eff_store_ids)
    lines = [f"**{time_label}（{d.isoformat()}）** 诊断扫描覆盖 **{summary['scanned_stores']}** 家门店，共 **{summary['flagged_stores']}** 家命中异常规则（严重度：高 {summary['by_severity_stores'].get('高', 0)} 家 / 中 {summary['by_severity_stores'].get('中', 0)} 家 / 低 {summary['by_severity_stores'].get('低', 0)} 家）：", ""]
    if summary["by_rule"]:
        for r in summary["by_rule"]:
            lines.append(f"- **{r['rule_name']}**（{r['cause_category']}）：{r['count']} 条记录")
    else:
        lines.append("- 未发现命中异常规则的门店，整体经营平稳。")
    lines.append("")
    if summary["top_stores"]:
        lines.append("**重点异常门店**（按严重度与营业额变化排序）：")
        rows = []
        for idx, r in enumerate(summary["top_stores"][:5], start=1):
            chg = r.get("changes", {})
            lines.append(f"{idx}. **{r['store_name']}**（{r['region']}）：{r['rule_name']}，营业额 {_fmt_metric('revenue', r.get('target', {}).get('revenue'), exact=True)}（{fmt_pct(chg.get('revenue_chg'))}），客流 {fmt_pct(chg.get('traffic_chg'))}、客单价 {fmt_pct(chg.get('ticket_chg'))}。")
            rows.append({
                "store": r["store_name"], "region": r["region"], "cause": r["cause_category"], "severity": r["severity"],
                "revenue": fmt_money_exact(r.get("target", {}).get("revenue")),
                "revenue_chg": fmt_pct(chg.get("revenue_chg")),
                "traffic_chg": fmt_pct(chg.get("traffic_chg")),
                "ticket_chg": fmt_pct(chg.get("ticket_chg")),
            })
        lines.append("")
        lines.append("> 想定位具体门店的原因，可以直接问：“{0} 上海人民广场店为什么营业额下降”。".format(phrase))
        table = {"columns": [
            {"key": "store", "label": "门店"}, {"key": "region", "label": "区域"}, {"key": "cause", "label": "主因"},
            {"key": "severity", "label": "严重度"}, {"key": "revenue", "label": "营业额"}, {"key": "revenue_chg", "label": "营业额变化"},
            {"key": "traffic_chg", "label": "客流变化"}, {"key": "ticket_chg", "label": "客单价变化"},
        ], "rows": rows}
    else:
        table = None
    chart = charts.vertical_bar_option(
        f"{time_label}异常诊断主因分布（门店主因条数）", [r["rule_name"] for r in summary["by_rule"]],
        [{"name": "命中条数", "data": [r["count"] for r in summary["by_rule"]], "color": charts.PALETTE[0]}], "条",
    ) if summary["by_rule"] else None
    answer_md = "\n".join(lines)
    sample_store = stores[0] if stores else None
    suggestions = []
    if sample_store is not None:
        suggestions.append({"label": f"为什么{sample_store.name}下降？", "type": "ask", "query": f"{phrase}{sample_store.name}为什么营业额下降"})
    suggestions.append({"label": "查看异常诊断", "type": "nav", "value": "diagnosis"})
    suggestions.append({"label": "按区域看营业额对比", "type": "ask", "query": f"{phrase}各区域营业额对比"})
    facts = {"date": d.isoformat(), "summary": {"flagged_stores": summary["flagged_stores"], "by_rule": summary["by_rule"], "top_stores": [{"store": r["store_name"], "rule": r["rule_name"], "revenue_chg": r.get("changes", {}).get("revenue_chg")} for r in summary["top_stores"][:5]]}}
    return {"answer_md": answer_md, "chart": chart, "table": table, "citations": [], "suggestions": suggestions, "hit": summary["record_count"] > 0 or summary["scanned_stores"] > 0, "footnotes": _footnotes(data_end), "facts": facts}


def _schedule_target_date(db: Session, query: str, parsed: dict) -> date:
    latest = get_latest_date(db)
    today = date.today()
    if "后天" in query:
        return today + timedelta(days=2)
    if "明天" in query or "明日" in query:
        return today + timedelta(days=1)
    if "元旦" in query:
        return date(today.year + 1, 1, 1)
    if resolve_time_range(query, latest)[3]:
        return date.fromisoformat(parsed["date_range"]["end"])
    return latest + timedelta(days=1)


def _exec_stock(db: Session, stores: list[Store], query: str, parsed: dict, explicit_date: bool) -> dict:
    names = {s.id:s.name for s in stores}
    items = db.scalars(select(InventoryItem).where(InventoryItem.store_id.in_(names))).all()
    selected = [i["ingredient"] for i in INGREDIENTS if i["ingredient"] in query]
    if explicit_date and any(str(i.updated_date) != parsed["date_range"]["end"] for i in items):
        return {"answer_md": "库存查询仅提供最新快照，请查询当前库存。", "hit": False}
    rows = []
    for i in items:
        if selected and i.ingredient not in selected:
            continue
        days = i.stock_qty / i.avg_daily_usage if i.avg_daily_usage else None
        if days is None:
            risk = "消耗数据不足"
        elif days < .8:
            risk = "缺货风险"
        elif days > i.shelf_life_days:
            risk = "积压风险"
        else:
            risk = "正常"
        if ("不足" in query or "缺货" in query) and risk != "缺货风险":
            continue
        if "积压" in query and risk != "积压风险":
            continue
        rows.append(dict(store=names[i.store_id], item=i.ingredient, stock=f"{i.stock_qty:g} {i.unit}",
                         days=round(days,2) if days is not None else None, risk=risk, day=str(i.updated_date)))
    if not rows:
        return {"answer_md": "当前范围未找到符合条件的库存记录。", "hit": False}
    rows.sort(key=lambda r:r["days"] if r["days"] is not None else float("inf"),reverse="积压" in query)
    cols = [dict(key=k,label=v) for k,v in zip(("store","item","stock","days","risk","day"),
            ("门店","食材","当前库存","可用天数","风险","快照日期"))]
    lines = [f"共 {len(rows)} 条库存记录，按库存可用天数排序，表格最多显示 50 条。"]
    if any(r["day"] < str(date.today()-timedelta(days=1)) for r in rows):
        lines.insert(0,"部分库存快照早于昨日，请核对快照日期并同步后再决定采购。")
    lines.extend(f"- {r['store']} · {r['item']}　{r['stock']}（{r['risk']}）" for r in rows[:5])
    return {"answer_md":"\n".join(lines),"hit":True,"table":{"columns":cols,"rows":rows[:50]},
            "footnotes":["库存可用天数按日均消耗估算，少于 0.8 天提示缺货，超过保质期提示积压。"]}


def _exec_schedule(db: Session, stores: list[Store], parsed: dict, data_end: date, query: str) -> dict:
    if not stores:
        return {"answer_md": "当前范围内没有可用的门店，请先选择门店。", "chart": None, "table": None, "citations": [], "suggestions": _default_suggestions(parsed, data_end), "hit": False, "footnotes": _footnotes(data_end), "facts": {}}
    if not parsed["filters"].get("store_ids"):
        # 未指定具体门店：说明方法并引导到门店选择，避免对任意门店生成误导性建议
        candidates = stores[:3]
        lines = [
            "排班与备货建议需要指定到具体门店。智能体会基于该店近 28 天同星期客流、近 7 日趋势和节假日系数，预测目标日营业额/客流/订单，再拆分到分时人手与食材采购。",
            "",
            "当前范围内可分析的门店示例：" + "、".join(f"**{s.name}**" for s in candidates) + "。",
            "",
            "可以直接问我，例如：“明天" + candidates[0].name + "排班怎么安排”或“元旦" + candidates[0].name + "排班和备货建议”，也可以前往「排班备货」页选择门店生成并推送企业微信。",
        ]
        suggestions = [
            {"label": f"明天{candidates[0].name}排班怎么安排", "type": "ask", "query": f"明天{candidates[0].name}排班怎么安排"},
            {"label": "去「排班备货」页生成", "type": "nav", "value": "schedule"},
        ]
        return {"answer_md": "\n".join(lines), "chart": None, "table": None, "citations": [], "suggestions": suggestions, "hit": False, "footnotes": _footnotes(data_end), "facts": {}}
    store = stores[0]
    target = _schedule_target_date(db, query, parsed)
    try:
        data = schedule_service.compute_advice(db, store, target, use_llm=False)
    except ValueError as exc:
        return {"answer_md": str(exc), "hit": False}
    d = target
    lines = [data["summary"], ""]
    for item in data["purchase"]:
        if item["ingredient"] in query:
            lines.insert(0,f"**{item['ingredient']}**：库存 {item['stock_qty']:g}{item['unit']}，预计消耗 {item['forecast_usage']:g}{item['unit']}，建议采购 {item['suggested_purchase']:g}{item['unit']}。")
    buys = [p for p in data["purchase"] if p["suggested_purchase"] > 0]
    if data["risks"]:
        lines.append("**库存风险**：" + "；".join(f"{p['ingredient']} {p['detail']}" for p in data["risks"]) + "。")
    elif buys:
        lines.append("**补货清单**：" + "、".join(f"{p['ingredient']} {p['suggested_purchase']:g}{p['unit']}" for p in buys[:5]) + "。")
    lines.append("")
    lines.append("> 可在「排班备货」页生成正式建议并一键推送企业微信（当前为模拟推送留痕，配置 Webhook 后真实发送）。")
    answer_md = "\n".join(lines)

    # 图表：分时订单 + 人手曲线
    x_labels = [h["label"] for h in data["hourly"]]
    series = [
        {"name": "预测订单(单/时)", "type": "bar", "data": [h["orders"] for h in data["hourly"]], "axis": 0, "color": "#CBD5E1"},
        {"name": "需求人手(人)", "type": "line", "data": [h["need"] for h in data["hourly"]], "axis": 1, "color": charts.PALETTE[4]},
        {"name": "当前在岗(人)", "type": "line", "data": [h["current_staff"] for h in data["hourly"]], "axis": 1, "color": charts.PALETTE[2]},
        {"name": "建议在岗(人)", "type": "line", "data": [h["suggested_staff"] for h in data["hourly"]], "axis": 1, "color": charts.PALETTE[0]},
    ]
    chart = charts.line_option(f"{store.name}·{d.month}月{d.day}日分时客流与排班曲线", x_labels, series, ("订单(单)", "人数(人)"))

    columns = [
        {"key": "name", "label": "班次"}, {"key": "time", "label": "时段"}, {"key": "current", "label": "当前在岗"},
        {"key": "suggested", "label": "建议人数"}, {"key": "gap", "label": "缺口"}, {"key": "note", "label": "说明"},
    ]
    rows = [
        {"name": s["name"], "time": s["time"], "current": str(s["current"]), "suggested": str(s["suggested"]),
         "gap": f"{s['gap']:+d}" if s["gap"] != 0 else "0", "note": s["note"]}
        for s in data["shifts"]
    ]
    suggestions = [
        {"label": "去生成并推送企业微信", "type": "nav", "value": "schedule"},
        {"label": f"看{store.name}近7天营业额趋势", "type": "ask", "query": f"近7天{store.name}营业额趋势"},
        {"label": "备货与损耗规则", "type": "ask", "query": "食材备货与损耗控制规范是什么"},
    ]
    facts = {"store": store.name, "date": d.isoformat(), "forecast_revenue": data["forecast_revenue"], "forecast_traffic": data["forecast_traffic"], "forecast_orders": data["forecast_orders"], "shifts": data["shifts"], "peaks": data["peaks"], "holiday": data["holiday_name"], "risks": [p["ingredient"] + ":" + p["risk_label"] for p in data["risks"]], "buys": [f"{p['ingredient']} {p['suggested_purchase']:g}{p['unit']}" for p in buys[:5]]}
    return {"answer_md": answer_md, "chart": chart, "table": {"columns": columns, "rows": rows}, "citations": [], "suggestions": suggestions, "hit": True, "footnotes": _footnotes(data_end), "facts": facts}


def _exec_knowledge(db: Session, query: str, data_end: date, scope=None) -> dict:
    docs = kb_service.search_docs(db, query, top_k=3, scope=scope)
    if not docs:
        return {"answer_md": "知识库中暂未检索到与该问题相关的口径或规范。可以换个说法，或前往「知识库」浏览全部文档。", "chart": None, "table": None, "citations": [], "suggestions": [{"label": "浏览知识库", "type": "nav", "value": "knowledge"}], "hit": False, "footnotes": ["检索范围：当前已发布的经营知识库"], "facts": {}}
    lines = ["根据集团知识库检索结果：", ""]
    citations = []
    for i, doc in enumerate(docs, start=1):
        lines.append(f"**{i}. 《{doc['title']}》**（{doc['doc_type']} · {doc['source']} · V{doc.get('version',1)}）")
        lines.append("")
        lines.append(doc["snippet"])
        lines.append("")
        citations.append({"index": i, "id": doc["id"], "title": doc["title"], "doc_type": doc["doc_type"], "source": doc["source"], "snippet": doc["snippet"], **{k:doc[k] for k in ("chunk_id","score","bm25","cosine","retrieval","version","scope_type","scope_value") if k in doc}})
    lines.append("> 以上内容来自本地知识库分段检索，完整条文可在「知识库」页查看。")
    suggestions = [
        {"label": "查看全部指标口径", "type": "nav", "value": "knowledge"},
        {"label": "昨天经营情况怎么样", "type": "ask", "query": "昨天经营情况怎么样"},
    ]
    return {"answer_md": "\n".join(lines), "chart": None, "table": None, "citations": citations, "suggestions": suggestions, "hit": True, "footnotes": ["知识库来源以各条引用为准，检索方式：关键词与段落相关度排序。"], "facts": {}}


# =====================================================================
# 主入口
# =====================================================================
_INTERPRET_STORE = re.compile(
    r"(?:请|帮我|请帮我)?(?:结合(?:历史|同星期)?基线)?(?:分析|解读|点评)(?:一下)?"
    r"(?:本店|我店|咱店)?(?:昨天|昨日|前天|昨儿)(?:本店|我店|咱店)?的?"
    r"(?:营业额|营收|销售额|客流量?|订单量|订单数|客单价)(?:的)?(?:变化|表现|情况)?[？?。]?"
)


_STORE_DATE_FOLLOWUP = re.compile(r"(?:那|换成|改看|改查)(?:昨天|昨日|前天)(?:的|呢)?[？?。]?")
_DIRECT_STORE_QUERY = re.compile(
    r"(?:请|帮我|请帮我)?(?:查询|查一下|看看|查)?(?:本店|我店|咱店)?"
    r"(?:昨天|昨日|昨儿|前天|今天|今日)?(?:本店|我店|咱店)?的?"
    r"(?:营业额|营收|销售额|客流量?|订单量|订单数|客单价|翻台率|损耗率|转化率|"
    r"卖了多少钱|来了多少人|出了多少单|每单平均多少钱)"
    r"(?:是多少|多少|是多少元|有多少|呢)?[？?。]?"
)


def store_summary(db, stores, parsed, latest, scope, timings=None):
    """权限收窄后只缓存单店历史日报。同步和诊断刷新时共同失效。"""
    period = parsed["date_range"]
    if (scope.get("type") != "store" or len(stores) != 1 or stores[0].id != scope["value"]
            or period["start"] != period["end"] or period["end"] >= date.today().isoformat()
            or period["end"] > latest.isoformat() or db.new or db.dirty or db.deleted):
        return _exec_summary(db, stores, parsed, latest)
    shop = stores[0]
    key = cache.aggregate_key("diag:", "daily-summary-v1", shop.id, shop.name, shop.manager_name,
                              shop.region, shop.city, shop.store_format, shop.table_count,
                              latest.isoformat(), period, parsed["dimension"], parsed["metrics"], parsed["filters"])
    loaded = False

    def load():
        nonlocal loaded
        loaded = True
        return _exec_summary(db, stores, parsed, latest)

    result = cache.remember(key, load, 30)
    if timings is not None:
        timings["summary_cache"] = "miss" if loaded else "hit"
    return result


def ask(db, **kwargs) -> dict:
    """非流式调用只返回最终结果。"""
    return next(event for event in ask_steps(db, **kwargs) if "log_id" in event)


def ask_steps(
    db: Session,
    *,
    query: str,
    session_id: str | None = None,
    role: str = "ops",
    scope: dict | None = None,
    gateway: LLMGateway | None = None,
    stream: bool = False,
):
    """问数主流程。

    Args:
        db: 数据库会话
        query: 用户自然语言问题
        session_id: 会话 ID（用于多轮上下文继承）
        role: manager（店长）| ops（区域运营）
        scope: {"type": "group"|"region"|"store", "value": "..."}，由前端按角色传入，服务端强制执行
        gateway: 大模型网关（默认全局单例）

    Returns:
        包含 answer_md / chart / table / parsed / mode 等字段的响应字典
    """
    started = time.perf_counter()
    timings = dict(parse_ms=0, parse_calls=0, narrative_ms=0, summary_cache="bypass")
    gateway = gateway or llm_gateway
    session_id = session_id or uuid.uuid4().hex[:16]
    scope = scope or {"type": "group", "value": ""}
    if role == "manager" and (
        scope.get("type") != "store" or not scope.get("value") or db.get(Store, scope["value"]) is None
    ):
        raise PermissionError("店长必须选择一家有效门店，仅可查看本门店数据。")
    if scope.get("type") == "region" and not scope.get("value", "").strip():
        raise PermissionError("请选择有效区域。")
    data_end = get_latest_date(db)
    today = date.today()

    state = cache.get_json(f"qa:session:{session_id}") or {}
    last_parsed = state.get("last_parsed") if state.get("scope") == scope and state.get("role") == role else None

    # 1) 规则解析（始终执行：用于兜底与显式信号判断）
    problem = dialogue.MISSING_CONTEXT if cache.degraded and not last_parsed and dialogue.needs_context(query) else ""
    try:
        rule_parsed, explicit = parse_with_rules(query, data_end, today=today)
    except ValueError:
        problem = "日期无效，请检查月份和天数，例如 2026-12-01。"
        rule_parsed, explicit = parse_with_rules("", data_end, today=today)
    store_hit = _resolve_store_mentions(db, query, rule_parsed)
    if store_hit:
        if scope["type"] == "store" and store_hit != scope["value"]:
            raise PermissionError("店长仅可查询本店")
        if scope["type"] == "region" and store_hit not in {s.id for s in get_store_scope(db, region=scope["value"])}:
            raise PermissionError("门店不存在或超出可用范围")
        explicit["filters"] = True
        explicit["dimension"] = True
        if rule_parsed["intent"] == "metric_query":
            rule_parsed["dimension"] = "store"
        if rule_parsed["intent"] == "metric_query" and rule_parsed["dimension"] == "store":
            rule_parsed["limit"] = 1

    problem = problem or dialogue.unsupported_metric(query)
    if not problem and dialogue.FUTURE.search(query) and rule_parsed["intent"] not in ("schedule", "knowledge"):
        problem = "未来营业日没有实际经营数据。可查询已同步的营业额或明天的排班建议。"
    business = explicit["metrics"] or store_hit or re.search(
        r"经营|生意|业绩|门店|本店|哪家店|哪些店|店型|商场店|街边店|下滑|降幅|异常|诊断|排班|备货|库存|"
        r"采购|食材|排几个人|人手|用工|巡店|营销|优惠|折扣|促销|会员|食品|卫生|复盘|损耗|订货|进货|缺人|高峰", query
    )
    date_only = (last_parsed and scope["type"]=="store" and state.get("latest")==str(data_end)
                 and last_parsed.get("intent")=="metric_query" and not last_parsed.get("condition")
                 and len(last_parsed.get("metrics",[]))==1 and explicit["time"]
                 and (last_parsed.get("filters") or {}).get("store_ids")==[scope["value"]]
                 and _STORE_DATE_FOLLOWUP.fullmatch(query.strip()))
    followup = last_parsed and (explicit["filters"] or date_only or re.fullmatch(
        r"(那|再看|只看)?(今天|昨天|前天|上周|本周|上月|本月|近\d+天|为什么|原因|为何|怎么回事|全国)(呢|的呢)?[？?]?", query
    ))
    if not problem and not business and "缺货" not in query and (not followup or re.search(r"天气|气温|股票|彩票", query)):
        problem = "请说明要查询的门店经营指标或业务问题，例如“昨天营业额是多少”。"
    stock_query = ("库存" in query or "缺货" in query) and rule_parsed["intent"] not in ("knowledge","schedule")
    ranked_diag = (
        not store_hit and "revenue" in rule_parsed["metrics"]
        and rule_parsed["intent"] == "diagnose"
        and re.search(r"哪家|哪个店|最低|最多|最大|最严重", query)
        and re.search(r"低|下滑|下降|跌幅|降幅", query)
        and not re.search(r"低于|[2-9二三四五六七八九十]家", query)
    )
    # 2) 大模型结构化解析（Dify 优先，其次通义千问）；知识类问题直接走规则
    parse_mode = "rule"
    chosen: dict | None = None
    direct = bool(scope.get("type") == "store" and explicit["metrics"]
                  and rule_parsed["intent"] == "metric_query" and not rule_parsed["condition"]
                  and _DIRECT_STORE_QUERY.fullmatch("".join(query.split())))
    if not problem and date_only:
        direct = True
        rule_parsed["metrics"] = list(last_parsed["metrics"])
    brief = bool(scope.get("type") == "store" and explicit["metrics"] and explicit["time"]
                 and rule_parsed["intent"] == "metric_query" and not rule_parsed["condition"]
                 and _INTERPRET_STORE.fullmatch("".join(query.split())))
    timings["route"] = "store_brief" if brief else "direct" if direct else "standard"
    timings["first_text_ms"] = None
    fallback = None
    if not (direct or brief) and not problem and not ranked_diag and not stock_query and gateway.active_provider != "rule" and rule_parsed["intent"] != "knowledge":
        system, user = build_parse_prompt(query, data_end, today, {"last_parsed": last_parsed})
        for attempt in range(2):
            prompt = system if not attempt else system + "\n上次结构无效，请重新生成完整 JSON，严格遵守字段类型及日期范围。"
            tick = time.perf_counter()
            timings["parse_calls"] += 1
            result = gateway.generate_json("qa_parse", prompt, user, context=json.dumps({"last_parsed": last_parsed}, ensure_ascii=False))
            timings["parse_ms"] += round((time.perf_counter()-tick)*1000, 2)
            if result is None:
                break
            llm_q = validated_model_query(
                extract_json(result.text), rule_parsed, explicit, data_end, query,
            )
            if llm_q is not None:
                chosen = merge_with_context(llm_q, explicit, last_parsed, query)
                parse_mode = result.provider
                break
    if chosen is None:
        if timings["parse_calls"]:
            fallback = "parse_unavailable" if result is None else "invalid_parse"
        chosen = merge_with_context(rule_parsed, explicit, last_parsed, query)
        parse_mode = "rule"

    # 3) 合并后再次确保门店指代生效
    if store_hit and not chosen["filters"].get("store_ids"):
        chosen["filters"]["store_ids"] = [store_hit]
    if store_hit and chosen["intent"] in ("metric_rank", "metric_compare", "metric_trend"):
        # 用户明确点名某门店时，按该门店概况回答（排名/对比类意图让位于单店查询）
        chosen["intent"] = "metric_query" if chosen["intent"] != "metric_trend" else "metric_trend"
        chosen["dimension"] = "store"
        chosen["limit"] = 1

    # 明示日期优先于模型推断，避免模型将缺数日期改写为最近有数据的一天。
    if explicit["time"]:
        chosen["date_range"] = rule_parsed["date_range"]
    if ranked_diag:
        # 排名候选范围来自用户本轮筛选和有效追问，不能让模型预选门店。
        chosen.update(intent="diagnose", metrics=["revenue"], dimension="store", limit=1,
                      rank_by="change" if re.search(r"下滑|下降|跌幅|降幅", query) else "value",
                      sort="asc", condition=rule_parsed["condition"])
    if stock_query:
        chosen.update(intent="inventory", metrics=[], dimension="store")
    if chosen["intent"] == "inventory" and not stock_query and explicit["metrics"]:
        chosen = rule_parsed
    if problem:
        chosen["intent"] = "unknown"

    # 4) 角色数据范围
    stores, scope_note = _effective_stores(db, scope, chosen)

    # 5) 执行
    lookup_start = time.perf_counter()
    intent = chosen["intent"]
    narrative_mode = "rule"
    if problem:
        res = {"answer_md": problem, "hit": False}
    elif intent not in ("knowledge", "schedule") and chosen["date_range"]["end"] > data_end.isoformat():
        res = {"answer_md": f"所查日期 {chosen['date_range']['end']} 的数据尚未同步，当前数据截至 {data_end}。", "hit": False}
    elif intent == "inventory":
        res = _exec_stock(db,stores,query,chosen,explicit["time"])
    elif intent == "knowledge":
        res = _exec_knowledge(db, query, data_end, scope)
    elif intent == "schedule":
        res = _exec_schedule(db, stores, chosen, data_end, query)
    elif ranked_diag:
        res = _ranked_diagnosis(db, stores, chosen, data_end)
    elif intent == "diagnose" and not stores:
        res = {"answer_md": "当前范围没有符合条件的门店。", "hit": False}
    elif intent == "diagnose":
        res = _exec_diagnose(db, stores, chosen, data_end)
    elif intent == "metric_rank":
        res = _exec_rank(db, stores, chosen, data_end)
    elif intent == "metric_compare":
        res = _exec_compare(db, stores, chosen, data_end)
    elif intent == "metric_trend":
        res = _exec_trend(db, stores, chosen, data_end)
    else:
        res = store_summary(db, stores, chosen, data_end, scope, timings) if direct or brief else _exec_summary(db, stores, chosen, data_end)
    timings["lookup_ms"] = round((time.perf_counter()-lookup_start)*1000, 2)
    timings["data_ready_ms"] = round((time.perf_counter()-started)*1000, 2)
    answer_md = res["answer_md"]
    facts = res.pop("facts", {})

    if role == "manager" and not scope_note and re.search(r"全国|全集团|全部门店|所有门店", query):
        scope_note = "当前为店长视角，仅可查看本门店数据。"
    # 6) 可选：大模型基于事实润色解读（仅非知识类且有事实数据时）
    if not fallback and not direct and not ranked_diag and gateway.active_provider != "rule" and intent != "knowledge" and res.get("hit") and facts:
        brief_prompt = None
        if brief:
            label = _metric_label(chosen["metrics"][0])
            brief_prompt = narrative.store_prompt(stores[0].name, chosen["date_range"]["start"], label, res["table"]["rows"])
        result = yield from narrative.interpret(
            gateway, answer_md, facts, scope_note, brief_prompt, stream=stream, timings=timings, started=started,
        )
        if not result:
            fallback = "narrative_unavailable"
        elif not _supported_narrative(result.text, answer_md, brief):
            fallback = "invalid_narrative"
        else:
            if isinstance(result, LLMResult) and result.node_ms:
                timings["dify_node_ms"] = result.node_ms
            answer_md = brief_prompt[0] + "\n\n" + result.text if brief_prompt else result.text
            narrative_mode = result.provider

    if fallback and res.get("hit"):
        timings["fallback"] = fallback
        notice = ("智能解读未通过数据核对，以下为本地查询结果。" if fallback.startswith("invalid")
                  else "智能解读暂时不可用，以下为本地查询结果。")
        answer_md = f"> {notice}\n\n{answer_md}"
    if scope_note:
        answer_md = f"> {scope_note}\n\n" + answer_md

    latency_ms = int((time.perf_counter() - started) * 1000)

    # 7) 日志与上下文
    log = QaLog(
        session_id=session_id, role=role, query=query, intent=intent,
        parsed_json=json.dumps(log_metadata(db, chosen), ensure_ascii=False), answer=answer_md[:4000],
        mode=parse_mode, narrative_mode=narrative_mode, hit=bool(res.get("hit")), latency_ms=latency_ms,
    )
    db.add(log)
    db.commit()
    db.refresh(log)

    if res.get("hit"):
        cache.set_json(
            f"qa:session:{session_id}",
            {"last_parsed": chosen, "role": role, "scope": scope, "latest": str(data_end),
             "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
            ttl=3600,
        )
    cache.invalidate_prefix("qa-stats:")
    monitoring.finish_qa(log.id, fallback, timings=timings)

    yield {
        "timings": timings,
        "log_id": log.id,
        "session_id": session_id,
        "mode": parse_mode,
        "narrative_mode": narrative_mode,
        "intent": intent,
        "parsed": chosen,
        "answer_md": answer_md,
        "chart": res.get("chart"),
        "table": res.get("table"),
        "citations": res.get("citations", []),
        "suggestions": res.get("suggestions", []),
        "footnotes": res.get("footnotes", []),
        "hit": bool(res.get("hit")),
        "latency_ms": latency_ms,
        "scope_note": scope_note,
    }


def reset_session(session_id: str) -> None:
    """清空问数会话上下文。"""
    cache.delete(f"qa:session:{session_id}")
    cache.delete(f"workflow:{session_id}")
    cache.delete(f"chatflow:{session_id}")
    cache.delete(f"qa:dialogue:{session_id}")


def submit_feedback(db: Session, log_id: int, feedback: str) -> dict | None:
    """提交问数回答的赞/踩反馈（用于持续优化提示词与解析规则）。"""
    log = db.get(QaLog, log_id)
    if log is None:
        return None
    log.feedback = feedback if feedback in ("up", "down") else None
    db.commit()
    cache.invalidate_prefix("qa-stats:")
    return {"log_id": log.id, "feedback": log.feedback}


def qa_stats(db: Session) -> dict:
    """问数运行统计：总次数、命中率、好评率、平均耗时。"""
    # 只取一行聚合结果，不加载问题、正文及解析 JSON。
    scored = QaLog.mode != "chatflow"
    total, samples, hits, up, down, latency = db.execute(select(
        func.count(QaLog.id),
        func.count(case((scored, 1))),
        func.count(case((scored & QaLog.hit.is_(True), 1))),
        func.count(case((QaLog.feedback == "up", 1))),
        func.count(case((QaLog.feedback == "down", 1))),
        func.sum(QaLog.latency_ms),
    )).one()
    avg_latency = round(float(latency) / total, 1) if total else 0.0
    return {
        "total": total,
        "hits": hits,
        "hit_samples": samples,
        "hit_rate": round(hits / samples * 100, 1) if samples else 0.0,
        "up": up,
        "down": down,
        "satisfaction": round(up / (up + down) * 100, 1) if (up + down) else None,
        "avg_latency_ms": avg_latency,
    }
