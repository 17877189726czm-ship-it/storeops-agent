"""15B 只为可核对的单店答复补充图表。云端文本不提供图表配置或权限。"""
import logging
import math
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..defaults import METRIC_META
from ..models import DailyMetric, Store
from .metrics import derive_metrics, pct_change
from .qa import BASE_METRICS
from .tool_executor import Params, execute

LABELS = {k: (METRIC_META[k]["label"], METRIC_META[k]["unit"]) for k in BASE_METRICS}
SOURCE = "来源：FastAPI · SQLite 演示库"
HEADER = re.compile(
    r"^\*\*(?:(经营趋势|相邻周期对比) · )?(S[0-9]{4}) · (?:([^\n*]+?) · )?"
    r"(\d{4}-\d{2}-\d{2})(?: 至 (\d{4}-\d{2}-\d{2}))?( 经营诊断)?\*\*$", re.M)
NOTICE = {"visual_notice": "未能核对本店数据或日期，暂不展示图表。"}


def _number(key, value):
    if value is None:
        return "—"
    if not math.isfinite(value):
        raise ValueError
    return format(value, ",.0f" if key in ("orders", "traffic") else ",.2f")


def _verify(db, scope, params, kind, body, facts, name):
    target, baseline = facts["target"], facts["baseline"]
    if kind in ("经营趋势", "相邻周期对比"):
        path = "metrics/trend" if kind == "经营趋势" else "metrics/compare"
        result = execute(db, path, params, scope)
        if not result["hit"]:
            raise ValueError
        expected = result["answer_md"].strip()
        if kind == "相邻周期对比":
            f = result["facts"]
            if body != expected + f"\n\n上期范围为 {f['previous_start']} 至 {f['previous_end']}。":
                raise ValueError
            return f["current"], f["previous"]
        if body != expected:
            raise ValueError
    elif name:
        expected = (f"营业额 **¥{target['revenue']:,.2f}**，订单 {target['orders']} 单，"
                    f"客流 {target['traffic']} 人，客单价 ¥{target['avg_ticket']:.2f}。")
        if body.splitlines()[0] != expected:
            raise ValueError
        if baseline and baseline["revenue"]:
            c = facts["changes"]
            comparison = (f"同星期营业额基线 ¥{baseline['revenue']:,.2f}，营业额 **{c['revenue_chg']:+.2f}%**，"
                          f"订单量 {c['orders_chg']:+.2f}%，客单价 {c['ticket_chg']:+.2f}%，客流 {c['traffic_chg']:+.2f}%。")
            if comparison not in body.splitlines():
                raise ValueError
        elif "缺少有效对比基线" not in body:
            raise ValueError
    else:
        expected = [f"- {LABELS[k][0]} **{_number(k, target[k])} {LABELS[k][1]}**"
                    for k in params.metrics]
        if body.splitlines() != expected:
            raise ValueError
    return target, baseline


def _build(db, inputs, match, body):
    kind, store, name, first, last, diagnosis = match.groups()
    start, end = date.fromisoformat(first), date.fromisoformat(last or first)
    if (inputs["scope_type"] != "store" or store != inputs["scope_value"]
            or str(end) > inputs["data_end"] or bool(name) != bool(diagnosis)
            or (diagnosis and (kind or last)) or (kind and not last)):
        return NOTICE
    shop = db.get(Store, store)
    if not shop or (name and shop.name != name):
        return NOTICE
    if diagnosis:
        keys = ["revenue", "orders", "traffic"]
    else:
        pattern = {"经营趋势": r"^- (?:累计)?(\w+?)(?: \*\*|区间均值约)",
                   "相邻周期对比": r"^- (.+?)从 "}.get(kind, r"^- (.+?) \*\*")
        labels = {label: k for k, (label, _) in LABELS.items()}
        keys = [labels[s] for s in re.findall(pattern, body, re.M) if s in labels]
    p = Params(store_id=store, date=end, start_date=start, metrics=keys)
    scope = dict(type="store", value=store)
    facts = execute(db, "diagnosis" if diagnosis else "metrics/query", p, scope)["facts"]
    target, baseline = _verify(db, scope, p, kind, body, facts, name)
    single = start == end and kind != "相邻周期对比"
    days = (end - start).days + 1
    since = end - timedelta(days=6) if single else start
    records = db.scalars(select(DailyMetric).where(
        DailyMetric.store_id == store, DailyMetric.biz_date.between(since if single else start - timedelta(days=days), end)))
    series = {r.biz_date: derive_metrics(revenue=r.revenue, orders=r.orders, traffic=r.traffic,
              waste_cost=r.waste_cost, table_count=shop.table_count) for r in records}
    if any(start + timedelta(days=i) not in series for i in range(days)):
        return NOTICE
    if not single and any(start - timedelta(days=i+1) not in series for i in range(days)):
        baseline = None
    dates = [since + timedelta(days=i) for i in range((end-since).days+1)]
    metrics, rows = [], []
    for k in dict.fromkeys(keys + list(LABELS)):
        label, unit = LABELS[k]
        current, old = target[k], (baseline or {}).get(k)
        points = unit == "%"
        delta = (round(current-old, 2) if points and old is not None else pct_change(current, old))
        if diagnosis and not points:
            delta = facts["changes"].get(k + "_chg", delta)
        change = "—" if delta is None else f"{delta:+.2f}" + (" 个百分点" if points else "%")
        rows.append(dict(metric=label, value=_number(k, current) + unit,
                         baseline=_number(k, old) + unit if old is not None else "—", change=change))
        metrics.append(dict(key=k, label=label, unit=unit, value=round(current, 2),
                            baseline=round(old, 2) if old is not None else None, delta=delta,
                            values=[series.get(d, {}).get(k) for d in dates]))
    ref = "同星期基线" if single else "上一周期"
    columns = [dict(key=k, label=v) for k, v in zip(rows[0], ["指标", "本期", ref, "变化"])]
    return dict(visual=dict(store=store, period=first if start == end else f"{first} 至 {last}",
                            dates=list(map(str, dates)), metrics=metrics, reference=ref,
                            trend=kind == "经营趋势" or not baseline),
                table=dict(columns=columns, rows=rows),
                footnotes=[f"图表取自 Web 本地演示库 · {store}，数据截至 {inputs['data_end']}。",
                           "基线取前四个同星期几的可用记录。" if single else "上期取前一个等长周期。",
                           "比例指标按百分点展示差值。缺测显示为空，基数为零时不计算相对变化。"],
                suggestions=[dict(type="ask", label="诊断当日营业额", query=f"诊断{store}在{end}的营业额异常"),
                             dict(type="ask", label="查看当日客流", query=f"查询{store}在{end}的客流")])


def enrich(db, answer, inputs):
    text = answer.replace("\r\n", "\n")
    match = HEADER.search(text)
    if not match or SOURCE not in text or text.count(SOURCE) != 1 or HEADER.search(text, match.end()):
        return {}
    try:
        body = text[match.end():].split(SOURCE, 1)[0].strip()
        return _build(db, inputs, match, body)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, PermissionError, SQLAlchemyError) as exc:
        logging.getLogger(__name__).info("15B skipped: %s", type(exc).__name__)
        return NOTICE
