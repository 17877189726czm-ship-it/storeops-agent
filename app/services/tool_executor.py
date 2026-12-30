"""仅执行已注册的本地计算。外部工具不写日报、不推送、不请求模型。"""
from datetime import date as Date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import charts, qa, review, scheduling
from .metrics import get_latest_date, get_prev_period, pct_change
from .nlu import parse_with_rules

# 任务名、只读端点、显示名称。API 与工作流共用同一份注册表。
REGISTRY = {
    "query": ("metrics/query", "经营概况"),
    "rank": ("metrics/rank", "门店排名"),
    "trend": ("metrics/trend", "经营趋势"),
    "compare": ("metrics/compare", "周期对比"),
    "diagnosis": ("diagnosis", "异常诊断"),
    "inventory": ("inventory", "库存查询"),
    "forecast": ("forecast", "客流预测"),
    "schedule": ("schedule", "排班与备货"),
    "review": ("review", "经营复盘"),
    "knowledge": ("knowledge", "知识检索"),
}
TOOLS = tuple(path for path, _ in REGISTRY.values())


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=300)
    region: str = Field(default="", max_length=20)
    store_id: str = Field(default="", max_length=16)
    date: Date | None = None
    start_date: Date | None = None
    target_date: Date | None = None
    metrics: list[Literal["revenue","orders","traffic","avg_ticket","conversion_rate","table_turnover","waste_rate"]] = Field(default_factory=lambda:["revenue"],min_length=1,max_length=3)
    dimension: Literal["store","region","city","format","none"] = "store"
    rank_by: Literal["value","change"] = "value"
    sort: Literal["asc","desc"] = "desc"
    limit: int = Field(default=5, ge=1, le=20, strict=True)
    period: Literal["daily","weekly"] = "daily"

    @model_validator(mode="after")
    def check_dates(self):
        if self.start_date and (not self.date or not 0 <= (self.date-self.start_date).days <= 90):
            raise ValueError("日期范围须为 1 至 91 天")
        return self


def scoped(db, scope, parsed):
    f = parsed["filters"]
    requested = {k:list(v) for k,v in f.items()}
    shops, note = qa._effective_stores(db, scope, parsed)
    if (not shops or note or
        any(set(requested[k]) - {getattr(s,attr) for s in shops}
            for k,attr in (("regions","region"),("store_ids","id"),("cities","city"),("formats","store_format"))) or
        any(requested[k] and any(getattr(s,attr) not in requested[k] for s in shops)
            for k,attr in (("regions","region"),("store_ids","id"),("cities","city"),("formats","store_format")))):
        raise PermissionError("门店不存在或超出可用范围")
    return shops


def compare_periods(db, shops, parsed):
    """按同一门店集合对比相邻等长周期，拒绝不完整样本。"""
    start, end = (Date.fromisoformat(parsed["date_range"][k]) for k in ("start", "end"))
    if not 0 <= (end - start).days <= 90:
        raise ValueError("对比周期须为 1 至 91 天")
    previous, previous_end = get_prev_period(start, end)
    tables = {s.id: s.table_count for s in shops}
    before, current = qa._acc(), qa._acc()
    for row in qa._fetch_period_rows(db, previous, end, list(tables)):
        qa._acc_add_row(before if row.biz_date < start else current, row, tables[row.store_id])
    expected = len(tables) * ((end - start).days + 1)
    if before["n"] != expected or current["n"] != expected:
        raise ValueError(f"{previous} 至 {end} 的门店日数据不完整，无法进行同口径对比。")
    a, b = qa._acc_snapshot(before), qa._acc_snapshot(current)
    metrics = parsed["metrics"][:3]
    lines = [f"共 {len(shops)} 家门店，本期 {start} 至 {end}，上期 {previous} 至 {previous_end}。"]
    rows = []
    for key in metrics:
        label = qa._metric_label(key)
        delta = pct_change(b[key], a[key])
        change = "上期为零，变化率不可计算" if delta is None else f"{delta:+.2f}%"
        if key in ("waste_rate", "conversion_rate"):
            change = f"{b[key] - a[key]:+.2f} 个百分点"
        old, new = (qa._fmt_metric(key, x[key], exact=True) for x in (a, b))
        gap = f"，差额 {b[key] - a[key]:+,.2f} 元" if key == "revenue" else ""
        lines.append(f"- {label}从 {old} 到 **{new}**，变化 {change}{gap}。")
        rows.append(dict(metric=label, previous=old, current=new, change=change))
    primary = metrics[0]
    chart = charts.vertical_bar_option("相邻周期对比", ["上期", "本期"],
        [dict(name=qa._metric_label(primary), data=[a[primary], b[primary]])])
    columns = [dict(key=k, label=v) for k,v in zip(rows[0], ["指标","上期","本期","变化"])]
    return dict(answer_md="\n".join(lines), hit=True, chart=chart, table=dict(columns=columns, rows=rows),
                facts=dict(previous=a, current=b, previous_start=str(previous), previous_end=str(previous_end),
                           start=str(start), end=str(end), stores=len(shops)))


def execute(db, tool, p: Params, scope, *, parsed=None):
    latest = get_latest_date(db)
    day = p.date or latest
    if tool not in TOOLS:
        raise ValueError("未注册的工具")
    if tool == "diagnosis" and p.start_date and p.start_date != day:
        raise ValueError("诊断仅支持单个营业日")
    if tool == "knowledge":
        if not p.query.strip():
            raise ValueError("请提供知识问题")
        return qa._exec_knowledge(db,p.query,latest,scope)
    if day > latest and tool not in ("schedule","forecast"):
        raise ValueError(f"数据仅同步至 {latest}")
    if parsed is None:
        parsed,_ = parse_with_rules("",latest)
        start = p.start_date or (day-timedelta(days=6) if tool=="metrics/trend" else day)
        parsed.update(metrics=p.metrics, dimension=p.dimension, sort=p.sort, rank_by=p.rank_by,
                      limit=p.limit, date_range=dict(start=str(start),end=str(day),label=str(day)))
        if p.region:
            parsed["filters"]["regions"] = [p.region]
        if p.store_id:
            parsed["filters"]["store_ids"] = [p.store_id]
    shops = scoped(db,scope,parsed)
    if tool=="metrics/compare":
        return compare_periods(db, shops, parsed)
    if tool == "metrics/query":
        if parsed["dimension"] in ("city","region","format"):
            return qa._exec_compare(db,shops,parsed,latest)
        result = qa.store_summary(db, shops, parsed, latest, scope)
        if result.get("hit") and len(shops) == 1 and p.store_id == shops[0].id:
            result["facts"]["store_id"] = shops[0].id
        return result
    if tool == "metrics/trend":
        return qa._exec_trend(db,shops,parsed,latest)
    if tool == "metrics/rank":
        if parsed.get("rank_by")=="change" and parsed["sort"]=="asc" and not parsed["condition"]:
            parsed["condition"] = dict(metric=qa.CHG_KEY_BY_METRIC[parsed["metrics"][0]],op="<",value=0)
        return qa._exec_rank(db,shops,parsed,latest)
    if tool == "inventory":
        return qa._exec_stock(db,shops,p.query,parsed,p.date is not None)
    if tool == "review":
        if len(shops)==1:
            kind,value = "store",shops[0].id
        elif len({s.region for s in shops})==1:
            kind,value = "region",shops[0].region
        else:
            kind,value = "group",""
        if {s.id for s in review._load_scope_stores(db,kind,value)[0]} != {s.id for s in shops}:
            raise ValueError("复盘仅支持一个门店、一个完整区域或集团")
        return review.generate_review(db,scope_type=kind,scope_value=value,period_type=p.period,
                                      end_date=day,use_llm=False,persist=False)
    if len(shops)!=1:
        raise ValueError("请指定一家门店")
    if tool=="diagnosis":
        return qa._exec_diagnose(db,shops,parsed,latest)
    advice = scheduling.compute_advice(db,shops[0],p.target_date or latest+timedelta(days=1),use_llm=False)
    if tool=="forecast":
        return {k:advice[k] for k in ("forecast_orders","forecast_traffic","forecast_revenue","hourly")}
    return advice
