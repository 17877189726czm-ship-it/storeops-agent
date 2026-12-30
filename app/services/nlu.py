"""自然语言问数解析：通义千问 / Dify 结构化解析（JSON Schema）+ 本地规则解析兜底。

统一输出 ParsedQuery 字典：
{intent, metrics, dimension, date_range{start,end,label}, filters{regions,cities,formats,store_ids},
 condition{metric,op,value}|None, sort, rank_by, limit}
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..defaults import FORMATS, REGION_CITIES, REGIONS

# ---------- 关键词表 ----------
METRIC_KEYWORDS: list[tuple[str, list[str]]] = [
    ("revenue", ["营业额", "营收", "销售额", "销售收入", "流水", "业绩", "收入", "卖了多少钱", "营业鹅", "营页额"]),
    ("traffic", ["客流量", "客流", "来客数", "进店人数", "进店量", "来了多少人"]),
    ("orders", ["订单量", "订单数", "成交单数", "单量", "订单", "出了多少单"]),
    ("avg_ticket", ["客单价", "笔单价", "每单平均多少钱", "均价"]),
    ("table_turnover", ["翻台率", "翻台"]),
    ("waste_rate", ["损耗率", "报损率", "损耗", "报损"]),
    ("conversion_rate", ["成交转化率", "转化率", "进店转化"]),
]
_METRIC_WORD_TO_KEY: list[tuple[str, str]] = sorted(
    [(word, key) for key, words in METRIC_KEYWORDS for word in words], key=lambda x: -len(x[0])
)
CHG_KEY_BY_METRIC = {
    "revenue": "revenue_chg",
    "traffic": "traffic_chg",
    "orders": "orders_chg",
    "avg_ticket": "ticket_chg",
    "table_turnover": "turnover_chg",
    "conversion_rate": "conversion_chg",
    "waste_rate": "waste_rate_diff",
}
VALID_METRICS = [k for k, _ in METRIC_KEYWORDS]
VALID_INTENTS = ["metric_rank", "metric_trend", "metric_compare", "metric_query", "diagnose", "knowledge", "schedule"]
VALID_DIMENSIONS = ["store", "region", "city", "format", "weekday", "date", "none"]
VALID_OPS = {"<", "<=", ">", ">="}
ALL_CITIES = [c for cities in REGION_CITIES.values() for c in cities]
FORMAT_ALIASES: list[tuple[str, str]] = [
    ("交通枢纽", "交通枢纽店"), ("枢纽", "交通枢纽店"),
    ("商场店", "商场店"), ("商场", "商场店"), ("购物中心", "商场店"),
    ("街边店", "街边店"), ("街边", "街边店"),
    ("社区店", "社区店"), ("社区", "社区店"),
]
FULLWIDTH = str.maketrans("０１２３４５６７８９", "0123456789")
CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
TREND_WORDS = ["趋势", "走势", "怎么变化", "如何变化", "每天", "每日", "逐日", "按天", "曲线"]
RANK_WORDS = ["哪家", "哪个门店", "哪个店", "哪几家", "哪些门店", "哪些店", "哪些", "排名", "排行", "top", "前几", "后几", "倒数", "最高", "最低", "最差", "最好", "最多", "最少", "垫底", "领先", "排名前", "排名后"]
DIAGNOSE_WORDS = ["有哪些异常", "有什么异常", "有啥异常", "为什么", "为何", "原因", "咋回事", "怎么回事", "诊断", "异常原因", "怎么下滑", "怎么下降", "为什么下滑", "为什么下降", "什么导致"]
SCHEDULE_WORDS = ["安排人员", "人员安排", "安排几个人", "安排人手", "排班", "人手", "备货", "备多少", "进货", "采购", "订货", "怎么排", "用工", "缺人", "高峰支援", "排几个人"]
KNOWLEDGE_WORDS = ["规范", "标准", "口径", "怎么算", "怎么计算", "如何计算", "如何算", "计算公式", "计算方式", "怎么统计", "定义", "规定", "流程", "sop", "指引", "制度", "审批", "巡店", "方法论", "复盘方法", "怎么复盘", "怎么订货", "怎么备货", "怎么排班", "如何排班", "如何订货"]


def cn_to_int(text: str) -> int | None:
    """把 1–99 的中文数字转成整数：十五 → 15，二十三 → 23，两 → 2。"""
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if "十" in text:
        left, _, right = text.partition("十")
        tens = CN_NUM.get(left, 1) if left else 1
        ones = CN_NUM.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(text) == 1 and text in CN_NUM:
        return CN_NUM[text]
    return None


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def resolve_time_range(text: str, data_end: date, *, today: date | None = None) -> tuple[date, date, str, bool]:
    """解析时间范围，返回 (start, end, label, explicit)。无法识别时返回 (None, None, '', False) 的等价物由调用方处理。"""
    today = today or date.today()
    # 1) 显式日期区间：2026-12-01 到 2026-12-07 / 12月1日到12月7日
    m = re.search(r"(20\d{2})[年\-/.](\d{1,2})[月\-/.](\d{1,2})日?\s*(?:到|至|~|—)\s*(20\d{2})[年\-/.](\d{1,2})[月\-/.](\d{1,2})日?", text)
    if m:
        s = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        e = date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
        return min(s, e), max(s, e), f"{s.month}月{s.day}日–{e.month}月{e.day}日", True
    m = re.search(r"(\d{1,2})月(\d{1,2})日?\s*(?:到|至|~|—)\s*(\d{1,2})月(\d{1,2})日?", text)
    if m:
        s = date(today.year, int(m.group(1)), int(m.group(2)))
        e = date(today.year, int(m.group(3)), int(m.group(4)))
        return min(s, e), max(s, e), f"{s.month}月{s.day}日–{e.month}月{e.day}日", True
    # 2) 单个显式日期
    m = re.search(r"(20\d{2})[年\-/.](\d{1,2})[月\-/.](\d{1,2})日?", text)
    if m:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return d, d, f"{d.month}月{d.day}日", True
    m = re.search(r"(\d{1,2})月(\d{1,2})[日号]", text)
    if m:
        d = date(today.year, int(m.group(1)), int(m.group(2)))
        return d, d, f"{d.month}月{d.day}日", True

    # 3) 相对日
    if any(w in text for w in ["大前天"]):
        d = today - timedelta(days=3)
        return d, d, "大前天", True
    if any(w in text for w in ["前天"]):
        d = today - timedelta(days=2)
        return d, d, "前天", True
    if any(w in text for w in ["昨天", "昨日", "昨儿"]):
        d = today - timedelta(days=1)
        return d, d, "昨天", True
    if any(w in text for w in ["今天", "今日"]):
        return today, today, "今天", True

    # 4) 近 N 天
    m = re.search(r"(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十]+)\s*(?:天|日)", text)
    if m:
        n = cn_to_int(m.group(1)) or 7
        n = max(1, min(n, 90))
        return data_end - timedelta(days=n - 1), data_end, f"近{n}天" if n > 1 else "最新数据", True
    for word, n in [("近一周", 7), ("最近一周", 7), ("近1周", 7), ("近两周", 14), ("最近两周", 14), ("近2周", 14), ("近半个月", 15), ("近一个月", 30), ("近30天", 30)]:
        if word in text:
            return data_end - timedelta(days=n - 1), data_end, f"近{n}天", True

    # 5) 周 / 月
    week_start = data_end - timedelta(days=data_end.weekday())
    if any(w in text for w in ["上周", "上星期", "上个星期"]):
        s = week_start - timedelta(days=7)
        e = week_start - timedelta(days=1)
        return s, e, "上周", True
    if any(w in text for w in ["本周", "这周", "本星期"]):
        return week_start, data_end, "本周", True
    first_this_month = data_end.replace(day=1)
    if any(w in text for w in ["上月", "上个月"]):
        prev_last = first_this_month - timedelta(days=1)
        return prev_last.replace(day=1), prev_last, "上月", True
    if any(w in text for w in ["本月", "这个月"]):
        return first_this_month, data_end, "本月", True
    return data_end, data_end, "", False


def _metric_before(text: str, pos: int, default: str, window: int = 14) -> str:
    """在指定位置之前的一小段文本里找最近的指标词。"""
    seg = text[max(0, pos - window) : pos]
    best: tuple[int, str] | None = None
    for word, key in _METRIC_WORD_TO_KEY:
        idx = seg.rfind(word)
        if idx != -1:
            score = idx + len(word)
            if best is None or score > best[0]:
                best = (score, key)
    return best[1] if best else default


def detect_metrics(text: str) -> list[str]:
    """按出现顺序返回文本中提到的指标（去重）。"""
    hits: list[tuple[int, str]] = []
    # 先匹配整段口语，避免把“平均订单金额”当成订单量。
    for key, pattern in (
        ("avg_ticket", r"(?:每笔|每单|一单|一笔)(?:订单)?(?:消费|平均|均价|(?:大概)?多少)|订单(?:均价|平均实收)|平均(?:一单|每单|订单金额)|客单加"),
        ("revenue", r"营业颚|进账多少|收款合计|实收多少|本店实收|(?:卖|收)(?:了|出去)?(?:多少|几)(?:元|块|钱)"),
        ("orders", r"单子(?:总共)?多少笔|(?:接|出|下|开|成交|有)了?(?:几|多少)单|接单数|定单量|(?:昨天|昨日|一共)(?:几|多少)单"),
        ("traffic", r"客留|到店人数|多少(?:位)?顾客|进了多少人|客人有多少位|多少人进门|进店的人数|来客多少人|顾客人数|(?:进店|来了?|进来了?)(?:几|多少)(?:位|人|个)|多少人来店"),
    ):
        match = re.search(pattern, text)
        if match:
            hits.append((match.start(), key))
    for word, key in _METRIC_WORD_TO_KEY:
        idx = text.find(word)
        if idx != -1:
            # 记录该指标最早出现位置（若同意指标多个别名取最靠前）
            hits.append((idx, key))
    hits.sort()
    result: list[str] = []
    for _, key in hits:
        if key not in result:
            result.append(key)
    return result


def parse_filters(text: str) -> dict:
    regions = [r for r in REGIONS if r in text]
    cities = [c for c in ALL_CITIES if c in text and not any(c in r for r in regions)]
    formats: list[str] = []
    for alias, fmt in FORMAT_ALIASES:
        if alias in text and fmt not in formats:
            # 避免“社区店”同时命中“社区”导致重复（同一 fmt 去重即可）
            formats.append(fmt)
    # 中文与数字同属 Unicode 单词字符。保留不合法的数字编号供范围校验拒绝。
    store_ids = [m.upper() for m in re.findall(r"(?<![a-z0-9])s[0-9]+(?![a-z0-9])", text, flags=re.IGNORECASE)]
    return {"regions": regions, "cities": cities, "formats": formats, "store_ids": store_ids}


def parse_condition(text: str, default_metric: str) -> tuple[dict | None, bool]:
    """解析阈值条件：下降超过 X%、损耗率超过 X%、营业额低于 X 万 等。"""
    # 1) 损耗率 / 转化率 绝对值阈值
    m = re.search(r"(损耗率|报损率|损耗|转化率|成交转化率)[^，。；\d]{0,6}?(?:超过|高于|大于|>=?|达到|达)\s*(\d+(?:\.\d+)?)\s*%", text)
    if m:
        metric = "waste_rate" if "损" in m.group(1) else "conversion_rate"
        return {"metric": metric, "op": ">=", "value": float(m.group(2))}, True

    # 2) 变化率条件：下降/下滑/跌幅 超过 X%
    m = re.search(r"(下降|下滑|减少|回落|下跌|负增长)\s*(?:了|幅度)?\s*(?:超过|超|大于|多于|达到|达|>=?)?\s*(\d+(?:\.\d+)?)\s*%", text)
    if m:
        metric_word = _metric_before(text, m.start(), default_metric)
        chg_key = CHG_KEY_BY_METRIC.get(metric_word, "revenue_chg")
        return {"metric": chg_key, "op": "<=", "value": -abs(float(m.group(2)))}, True
    m = re.search(r"(跌幅|降幅)\s*(?:超过|超|大于|>=?|达到)?\s*(\d+(?:\.\d+)?)\s*%", text)
    if m:
        metric_word = _metric_before(text, m.start(), default_metric)
        return {"metric": CHG_KEY_BY_METRIC.get(metric_word, "revenue_chg"), "op": "<=", "value": -abs(float(m.group(2)))}, True

    # 3) 绝对值阈值：营业额低于 5 万 / 客流超过 500 等
    m = re.search(r"(营业额|营收|销售额|流水|业绩|客流量|客流|客单价|订单量|订单数|单量|翻台率)\s*(?:低于|少于|不足|小于|<=|<|超过|高于|大于|>=?)\s*(\d+(?:\.\d+)?)\s*(万|w|k)?\s*(?:元|人|单|次)?", text)
    if m:
        word = m.group(1)
        metric_key = next((k for w, k in _METRIC_WORD_TO_KEY if w == word), "revenue")
        op_text = m.group(0)
        op = "<=" if any(t in op_text for t in ["低于", "少于", "不足", "小于", "<"]) else ">="
        value = float(m.group(2))
        unit = (m.group(3) or "").lower()
        if unit in ("万", "w"):
            value *= 10000
        elif unit == "k":
            value *= 1000
        return {"metric": metric_key, "op": op, "value": value}, True
    return None, False


def _parse_limit(text: str, default: int = 5) -> tuple[int, bool]:
    m = re.search(r"(?:前|后|top|倒数)\s*([0-9]+)", text)
    if m:
        return max(1, min(int(m.group(1)), 20)), True
    m = re.search(r"([0-9]+)\s*(?:家|个|名|位|间|条)", text)
    if m:
        return max(1, min(int(m.group(1)), 20)), True
    m = re.search(r"(?:前|后|top)\s*([一二两三四五六七八九十]+)", text)
    if m:
        n = cn_to_int(m.group(1))
        if n:
            return max(1, min(n, 20)), True
    return default, False


def parse_with_rules(text: str, data_end: date, *, today: date | None = None) -> tuple[dict, dict]:
    """本地规则解析（无大模型 / 大模型失败时兜底），同时输出结构化查询与显式信号。"""
    raw = (text or "").strip()
    norm = raw.translate(FULLWIDTH).lower()

    start, end, time_label, has_time = resolve_time_range(norm, data_end, today=today)
    metrics = detect_metrics(norm)
    has_metric = bool(metrics)
    if not metrics:
        metrics = ["revenue"]
    primary = metrics[0]

    filters = parse_filters(norm)
    condition, has_condition = parse_condition(norm, primary)

    is_knowledge = any(w in norm for w in KNOWLEDGE_WORDS) and not any(w in norm for w in ["排班建议", "备货建议", "人手建议"])
    is_diagnose = any(w in norm for w in DIAGNOSE_WORDS)
    is_schedule = any(w in norm for w in SCHEDULE_WORDS) and not is_knowledge

    region_dim = any(w in norm for w in ["各区域", "区域", "大区", "各地区", "地区", "分区"])
    city_dim = any(w in norm for w in ["各城市", "城市", "各城"])
    format_dim = any(w in norm for w in ["门店类型", "店型", "业态", "各类型", "类型"])
    is_trend = any(w in norm for w in TREND_WORDS)
    is_rank = any(w in norm for w in RANK_WORDS)

    dimension = "none"
    intent = "metric_query"
    has_dimension = False

    if is_knowledge:
        intent = "knowledge"
        dimension, has_dimension = "none", True
    elif is_diagnose:
        intent = "diagnose"
        dimension, has_dimension = "store", True
    elif is_schedule:
        intent = "schedule"
        dimension, has_dimension = "store", True
    elif region_dim:
        intent, dimension, has_dimension = "metric_compare", "region", True
    elif city_dim:
        intent, dimension, has_dimension = "metric_compare", "city", True
    elif format_dim:
        intent, dimension, has_dimension = "metric_compare", "format", True
    elif is_trend:
        intent, dimension, has_dimension = "metric_trend", "date", True
    elif is_rank or has_condition:
        # 带阈值条件（如“下降超过20%的门店”“损耗率超过8%的门店”）默认按门店排行/筛选列表返回
        intent, dimension, has_dimension = "metric_rank", "store", True
    elif (end - start).days >= 1:
        # 没有维度但时间跨度 > 1 天：按整体趋势回答
        intent, dimension, has_dimension = "metric_trend", "date", False
    else:
        intent, dimension, has_dimension = "metric_query", "none", False

    sort = "desc"
    rank_by = "value"
    chg_rank_words = ["下滑", "下降", "跌幅", "降幅", "拖累", "负增长", "减少"]
    if intent == "metric_rank":
        wants_low = any(w in norm for w in ["最低", "最少", "最差", "垫底", "倒数", "后", "低", "差", "少", "下滑", "下降", "跌"])
        sort = "asc" if wants_low else "desc"
        if has_condition and str(condition["metric"]).endswith("_chg") and condition["op"] == "<=":
            rank_by = "change"
            sort = "asc"
        elif any(w in norm for w in chg_rank_words) and not any(w in norm for w in ["低于", "少于", "不足", "最高", "最多"]):
            rank_by = "change"
            sort = "asc"
    elif intent == "metric_compare":
        sort = "desc"
    limit_default = 5 if intent == "metric_rank" else (10 if intent == "metric_compare" else 20)
    limit, has_limit = _parse_limit(norm, limit_default)
    if intent not in ("metric_rank",):
        limit = max(limit, 1) if has_limit else limit_default

    # 时间默认值（未显式给出时按意图取默认）
    if not has_time:
        if intent == "metric_trend":
            start, end, time_label = data_end - timedelta(days=6), data_end, "近7天"
        else:
            start, end, time_label = data_end, data_end, "最新数据"
    if not time_label:
        time_label = f"{start.month}月{start.day}日" if start == end else f"{start.month}月{start.day}日–{end.month}月{end.day}日"

    parsed = {
        "intent": intent,
        "metrics": metrics,
        "dimension": dimension,
        "date_range": {"start": start.isoformat(), "end": end.isoformat(), "label": time_label},
        "filters": filters,
        "condition": condition,
        "sort": sort,
        "rank_by": rank_by,
        "limit": limit,
    }
    explicit = {
        "time": has_time,
        "metrics": has_metric,
        "dimension": has_dimension or is_knowledge or is_diagnose or is_schedule or bool(filters["store_ids"]),
        "filters": any(filters.values()),
        "condition": has_condition,
        "limit": has_limit,
        "intent": is_knowledge or is_diagnose or is_schedule or has_dimension,
    }
    return parsed, explicit


# ---------- 大模型结构化解析 ----------
class StrictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class DateWindow(StrictOutput):
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def validate_window(self):
        if not 0 <= (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days <= 120:
            raise ValueError("无效日期区间")
        return self


class QueryFilters(StrictOutput):
    regions: list[Literal[tuple(REGIONS)]]
    cities: list[Literal[tuple(ALL_CITIES)]]
    formats: list[Literal[tuple(FORMATS)]]
    store_ids: list[str]

    @model_validator(mode="after")
    def validate_ids(self):
        if any(not re.fullmatch(r"[sS][0-9]{3,4}", sid) for sid in self.store_ids):
            raise ValueError("门店编号无效")
        return self


class Threshold(StrictOutput):
    metric: Literal[tuple(VALID_METRICS + list(CHG_KEY_BY_METRIC.values()))]
    op: Literal["<", "<=", ">", ">="]
    value: float


class QueryOutput(StrictOutput):
    intent: Literal[tuple(VALID_INTENTS)]
    metrics: list[Literal[tuple(VALID_METRICS)]] = Field(min_length=1, max_length=3)
    dimension: Literal[tuple(VALID_DIMENSIONS)]
    date_range: DateWindow
    filters: QueryFilters
    condition: Threshold | None
    sort: Literal["asc", "desc"]
    rank_by: Literal["value", "change"]
    limit: int = Field(ge=1, le=20)


QUERY_JSON_SCHEMA = QueryOutput.model_json_schema()


def build_parse_prompt(text: str, data_end: date, today: date, context: dict | None = None) -> tuple[str, str]:
    """构造通义千问/Dify 结构化问数解析提示词（角色 + JSON Schema + 口径约束 + few-shot）。"""
    yesterday = (today - timedelta(days=1)).isoformat()
    d0 = data_end.isoformat()
    d6 = (data_end - timedelta(days=6)).isoformat()
    week_start = data_end - timedelta(days=data_end.weekday())
    lw_start = week_start - timedelta(days=7)
    lw_end = week_start - timedelta(days=1)
    month_start = data_end.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    system = f"""你是连锁餐饮集团「门店经营智能体」的问数解析器。你的唯一任务：把店长/区域运营的中文问题转换为严格符合 JSON Schema 的结构化查询，不要回答问题本身，不要输出 JSON 以外的任何文字。

当前日期：{today.isoformat()}；经营数据最新可用日期（数据截止日）：{d0}。
相对时间一律换算为具体日期（ISO 格式 YYYY-MM-DD）：
- 昨天 = {(today - timedelta(days=1)).isoformat()}；前天 = {(today - timedelta(days=2)).isoformat()}；今天 = {today.isoformat()}，不得用旧数据替代
- 近7天 = {d6} ~ {d0}；近30天 = {(data_end - timedelta(days=29)).isoformat()} ~ {d0}
- 上周 = {lw_start.isoformat()} ~ {lw_end.isoformat()}（数据截止日所在周的上一周，周一至周日）；本周 = {week_start.isoformat()} ~ {d0}
- 本月 = {month_start.isoformat()} ~ {d0}；上月 = {prev_month_start.isoformat()} ~ {prev_month_end.isoformat()}
- 未提及时间时：metric_rank / metric_compare / diagnose 默认最新数据（{d0} ~ {d0}）；metric_trend 默认近7天（{d6} ~ {d0}）。few-shot 里的“近7天”示例只是因为问题里明确写了“近7天”，没有写时间的问题不要套用近7天。

字段规则：
1. intent：metric_rank（门店排名/带阈值条件的门店清单，如“哪些门店”）、metric_compare（按区域/城市/店型对比）、metric_trend（时间趋势）、metric_query（整体或单店概况）、diagnose（询问为什么/原因/诊断异常）、knowledge（问指标口径、巡店/排班/备货指引、营销规范、SOP/制度等文档类知识）、schedule（针对具体门店的排班、人手、备货、采购安排）。提到“指引/规范/标准/口径/SOP/制度/怎么算”等属于 knowledge，即使问题里含“排班/备货”字样；schedule 仅用于要落地的排班/备货安排。
2. metrics：从用户问题中提到的指标里选，按主到次排序；即使 intent 是 knowledge / schedule，也要照实填入问题中出现的指标（例如“损耗率怎么计算” → ["waste_rate"]）；完全未提到时才默认 ["revenue"]。可选：revenue 营业额、orders 订单量、traffic 客流、avg_ticket 客单价、table_turnover 翻台率、waste_rate 损耗率、conversion_rate 成交转化率。
3. dimension：metric_rank、diagnose、schedule 用 store；metric_compare 用 region/city/format；metric_trend 用 date；metric_query、knowledge 用 none。
4. filters：仅填用户明确提到的区域/城市/店型；区域枚举 {REGIONS}；城市枚举 {ALL_CITIES}；店型枚举 {FORMATS}；store_ids 仅在用户给出 S0001 这类编号时填写。
5. condition：用户给出阈值筛选时填写。变化类条件用 *_chg 指标（如“营业额下降超过20%” → revenue_chg <= -20）。绝对值条件：超过/高于/大于 → >=；低于/少于/不足/小于 → <=；只有明确写“严格小于/严格大于”才用 < 或 >。示例：“损耗率超过8%” → waste_rate >= 8；“营业额低于5万” → revenue <= 50000；“翻台率低于2” → table_turnover <= 2。没有则为 null。
6. sort：最低/最差/下滑最多 → asc；最高/最好/前几 → desc。
7. rank_by：按数值排（value）或按相对同星期基线的变化排（change，如“下滑最多/降幅最大/哪些店下降超过20%”）。
8. limit：未提及条数时默认 5（metric_rank）/ 10（metric_compare）/ 20（其他意图）；用户说“前3/5家/TOP10”时取对应数字，最大 20。
9. 仅当【用户问题】明显是承接【上一轮上下文】的追问（例如“那华东区呢”“只看商场店”“为什么”）时，才继承上一轮省略的指标/时间/维度/条件/过滤条件；如果是一个新的独立问题（包含新的指标、时间、维度或问法完整），不要继承上一轮内容。

JSON Schema：
{json.dumps(QUERY_JSON_SCHEMA, ensure_ascii=False)}

示例：
Q: 哪家店昨天营业额低
A: {{"intent":"metric_rank","metrics":["revenue"],"dimension":"store","date_range":{{"start":"{yesterday}","end":"{yesterday}"}},"filters":{{"regions":[],"cities":[],"formats":[],"store_ids":[]}},"condition":null,"sort":"asc","rank_by":"value","limit":5}}
Q: 近7天各区域营业额和客单价对比
A: {{"intent":"metric_compare","metrics":["revenue","avg_ticket"],"dimension":"region","date_range":{{"start":"{d6}","end":"{d0}"}},"filters":{{"regions":[],"cities":[],"formats":[],"store_ids":[]}},"condition":null,"sort":"desc","rank_by":"value","limit":10}}
Q: 昨天营业额下降超过20%的门店有哪些
A: {{"intent":"metric_rank","metrics":["revenue"],"dimension":"store","date_range":{{"start":"{yesterday}","end":"{yesterday}"}},"filters":{{"regions":[],"cities":[],"formats":[],"store_ids":[]}},"condition":{{"metric":"revenue_chg","op":"<=","value":-20}},"sort":"asc","rank_by":"change","limit":5}}
Q: 门店折扣审批有什么规定
A: {{"intent":"knowledge","metrics":["revenue"],"dimension":"none","date_range":{{"start":"{d0}","end":"{d0}"}},"filters":{{"regions":[],"cities":[],"formats":[],"store_ids":[]}},"condition":null,"sort":"desc","rank_by":"value","limit":5}}
Q: 上海人民广场店昨天为什么营业额下滑
A: {{"intent":"diagnose","metrics":["revenue"],"dimension":"store","date_range":{{"start":"{yesterday}","end":"{yesterday}"}},"filters":{{"regions":[],"cities":["上海"],"formats":[],"store_ids":[]}},"condition":null,"sort":"desc","rank_by":"value","limit":1}}

只输出 JSON 对象。"""
    ctx_text = json.dumps(context or {}, ensure_ascii=False)
    user = f"【上一轮上下文】\n{ctx_text}\n\n【用户问题】\n{text}"
    return system, user


_TIME_SIGNAL_RE = re.compile(
    r"(昨天|昨日|昨儿|前天|今天|今日|明天|后天|最近|过去|近\s*[0-9一二两三四五六七八九十半]"
    r"|\d+\s*(?:天|日|周|个月|月|季度|年)|\d{4}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}"
    r"|周|星期|礼拜|月|季度|年|假期|节假|元旦|春节|国庆|周末)"
)


def validated_model_query(candidate, rules, explicit, data_end, query):
    """校验模型结构与用户明示条件。返回 None 由调用者重试或回退到规则。"""
    if not candidate:
        return None
    fields = ("dimension", "filters", "condition", "sort", "rank_by", "limit")
    defaults = {key: rules[key] for key in fields}
    try:
        raw = QueryOutput.model_validate({**defaults, **candidate}).model_dump()
    except ValueError:
        return None
    if explicit["metrics"] and raw["metrics"] != rules["metrics"]:
        return None
    if raw["filters"]["store_ids"] and not rules["filters"]["store_ids"]:
        return None
    for key, values in rules["filters"].items():
        if values and set(values) != set(raw["filters"][key]):
            return None
    return normalize_llm_query(raw, data_end, query)


def normalize_llm_query(data: dict, data_end: date, query: str | None = None) -> dict | None:
    """校验并规范化大模型返回的 JSON，非法返回 None（由调用方回退规则解析）。

    query 非空时增加一条确定性护栏：用户问题里完全没有任何时间表述时，日期范围一律取
    系统默认（趋势取近 7 天，其余取数据截止日当天），避免模型自行把“各区域对比”理解成近 7 天。
    """
    if not isinstance(data, dict):
        return None
    intent = data.get("intent")
    if intent not in VALID_INTENTS:
        return None
    metrics = [m for m in (data.get("metrics") or []) if m in VALID_METRICS]
    if not metrics:
        metrics = ["revenue"]
    metrics = metrics[:3]
    dimension = data.get("dimension") if data.get("dimension") in VALID_DIMENSIONS else "none"
    dr = data.get("date_range") or {}
    try:
        start = date.fromisoformat(str(dr.get("start"))[:10])
        end = date.fromisoformat(str(dr.get("end"))[:10])
    except (ValueError, TypeError):
        return None
    if start > end:
        start, end = end, start
    if (end - start).days > 120:
        return None
    if query is not None and not _TIME_SIGNAL_RE.search(query):
        if intent == "metric_trend":
            start, end = data_end - timedelta(days=6), data_end
        else:
            start = end = data_end

    raw_filters = data.get("filters") or {}
    filters = {
        "regions": [r for r in (raw_filters.get("regions") or []) if r in REGIONS],
        "cities": [c for c in (raw_filters.get("cities") or []) if c in ALL_CITIES],
        "formats": [f for f in (raw_filters.get("formats") or []) if f in FORMATS],
        "store_ids": [str(s).upper() for s in (raw_filters.get("store_ids") or []) if re.fullmatch(r"[sS]\d{3,4}", str(s))],
    }
    condition = data.get("condition")
    if isinstance(condition, dict):
        metric, op, value = condition.get("metric"), condition.get("op"), condition.get("value")
        if metric not in CHG_KEY_BY_METRIC.values() and metric not in VALID_METRICS:
            condition = None
        elif op not in VALID_OPS or not isinstance(value, (int, float)):
            condition = None
        else:
            condition = {"metric": metric, "op": op, "value": float(value)}
    else:
        condition = None
    sort = data.get("sort") if data.get("sort") in ("asc", "desc") else "desc"
    rank_by = data.get("rank_by") if data.get("rank_by") in ("value", "change") else "value"
    try:
        limit = int(data.get("limit", 5))
    except (TypeError, ValueError):
        limit = 5
    limit = max(1, min(limit, 20))
    label = f"{start.month}月{start.day}日" if start == end else f"{start.month}月{start.day}日–{end.month}月{end.day}日"
    return {
        "intent": intent, "metrics": metrics, "dimension": dimension,
        "date_range": {"start": start.isoformat(), "end": end.isoformat(), "label": label},
        "filters": filters, "condition": condition, "sort": sort, "rank_by": rank_by, "limit": limit,
    }


FOLLOWUP_PREFIXES = ("那", "再看", "还有", "其中", "只", "换成", "改成", "如果", "他们", "这些", "同样", "再按", "再", "对比一下", "另外")


def metric_followup(query: str) -> bool:
    q = query.strip().rstrip("？?。！!")
    return q.endswith("呢") and any(q[:-1] == word for word, _ in _METRIC_WORD_TO_KEY)


def is_followup_query(query: str, explicit: dict) -> bool:
    """判断是否为承接上一轮的追问（如“那华东区呢”“只看商场店”），避免新话题误继承上下文。"""
    q = (query or "").strip()
    if not q:
        return False
    if metric_followup(q) or (len(q) <= 12 and any(q.startswith(p) for p in FOLLOWUP_PREFIXES)):
        return True
    # 极短且未给出任何指标/时间/维度/过滤/条件信号，例如“为什么”“看看客流”
    if len(q) <= 8 and not any(explicit.get(k) for k in ("time", "metrics", "dimension", "filters", "condition")):
        return True
    return False


def merge_with_context(parsed: dict, explicit: dict, last: dict | None, query: str = "") -> dict:
    """多轮问数上下文继承：仅当本轮是追问时，未显式提及的字段沿用上一轮。"""
    if not last or not is_followup_query(query, explicit):
        return parsed
    merged = json.loads(json.dumps(parsed))

    if not explicit.get("time") and last.get("date_range"):
        merged["date_range"] = last["date_range"]
    if not explicit.get("metrics") and last.get("metrics"):
        merged["metrics"] = last["metrics"]
    if not explicit.get("condition") and last.get("condition") and not metric_followup(query):
        merged["condition"] = last["condition"]
    inherit_view = not metric_followup(query) or last.get("intent") in ("metric_query", "metric_rank", "metric_trend", "metric_compare")
    if inherit_view and not explicit.get("dimension") and last.get("intent") and last.get("dimension"):
        merged["intent"] = last["intent"]
        merged["dimension"] = last["dimension"]
        merged["sort"] = last.get("sort", merged["sort"])
        merged["rank_by"] = last.get("rank_by", merged["rank_by"])
        if not explicit.get("limit"):
            merged["limit"] = last.get("limit", merged["limit"])

    # 过滤条件：同类覆盖、异类叠加；切换区域时清掉旧城市，仅指定城市时清掉旧区域
    last_filters = last.get("filters") or {}
    new_filters = merged.get("filters") or {}
    if not explicit.get("filters"):
        merged["filters"] = last_filters
    else:
        combined = {k: list(last_filters.get(k, [])) for k in ("regions", "cities", "formats", "store_ids")}
        for key in ("regions", "cities", "formats", "store_ids"):
            if new_filters.get(key):
                combined[key] = new_filters[key]
        if new_filters.get("regions") and not new_filters.get("cities"):
            combined["cities"] = []
        if new_filters.get("cities") and not new_filters.get("regions"):
            combined["regions"] = []
        if (new_filters.get("regions") or new_filters.get("cities")) and not new_filters.get("store_ids"):
            combined["store_ids"] = []
        if new_filters.get("store_ids"):
            combined["regions"], combined["cities"], combined["formats"] = [], [], []
        merged["filters"] = combined
    return merged
