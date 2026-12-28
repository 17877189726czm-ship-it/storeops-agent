"""Golden 问数评测核心：数据集加载、相对日期解析、逐字段对比与汇总。

数据集位于 ``eval/golden_qa.jsonl``（每行一条 JSON），字段：
``id / query / category / expect``。期望值里的日期用相对规则描述（``days`` /
``last_week`` / ``this_month``），这样数据截止日变化后仍可复跑。
"""
from __future__ import annotations

import json
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from .llm import extract_json, llm_gateway
from .metrics import get_latest_date
from .nlu import build_parse_prompt, merge_with_context, normalize_llm_query, parse_with_rules

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
GOLDEN_PATH = ROOT_DIR / "eval" / "golden_qa.jsonl"

CHECK_FIELDS = ["intent", "metrics", "dimension", "date_range", "filters", "condition", "sort", "rank_by", "limit"]
FIELD_LABELS = {
    "intent": "意图",
    "metrics": "指标",
    "dimension": "维度",
    "date_range": "时间范围",
    "filters": "过滤条件",
    "condition": "阈值条件",
    "sort": "排序方向",
    "rank_by": "排序依据",
    "limit": "条数",
}
CORE_FIELDS = ["intent", "metrics", "dimension", "date_range", "filters", "condition"]


def load_golden_set(path: str | Path | None = None) -> list[dict]:
    """读取 JSONL 评测集（忽略空行与 # 注释）。"""
    p = Path(path) if path else GOLDEN_PATH
    items: list[dict] = []
    for lineno, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{p}:{lineno} JSON 解析失败：{exc}") from exc
        if not isinstance(data, dict) or "query" not in data or "expect" not in data:
            raise ValueError(f"{p}:{lineno} 缺少 query / expect 字段")
        data.setdefault("id", f"q{lineno}")
        data.setdefault("category", "general")
        items.append(data)
    return items


def resolve_expected_date(spec: dict, data_end: date) -> tuple[date, date]:
    """把相对日期描述解析成 (start, end)。

    - ``{"days": [start_offset, end_offset]}``：相对数据截止日往前推的天数（0 = 昨天/截止日）
    - ``{"last_week": true}``：截止日所在周的上一周（周一 ~ 周日）
    - ``{"this_month": true}``：截止日所在月的 1 号 ~ 截止日
    """
    if "days" in spec:
        start_off, end_off = spec["days"]
        return data_end - timedelta(days=int(start_off)), data_end - timedelta(days=int(end_off))
    if spec.get("last_week"):
        week_start = data_end - timedelta(days=data_end.weekday())
        return week_start - timedelta(days=7), week_start - timedelta(days=1)
    if spec.get("this_month"):
        return data_end.replace(day=1), data_end
    raise ValueError(f"未知的日期规则：{spec}")


def build_expected(item: dict, data_end: date) -> dict:
    """合并期望字段并解析日期，附带 _skip 集合（不参与对比的字段）。"""
    spec = item["expect"]
    expected: dict = {k: spec[k] for k in CHECK_FIELDS if k in spec}
    if "date" in spec and spec["date"] is not None:
        start, end = resolve_expected_date(spec["date"], data_end)
        expected["date_range"] = {"start": start.isoformat(), "end": end.isoformat()}
    skip = {str(s) for s in (spec.get("skip") or [])}
    for key in ("date_range", "condition", "sort", "rank_by", "limit"):
        if key not in expected:
            skip.add(key)
    expected["_skip"] = skip
    return expected


def _condition_equal(actual: object, expected: object) -> bool:
    if expected is None:
        return actual is None
    if not isinstance(actual, dict):
        return False
    exp = expected  # type: ignore[assignment]
    if actual.get("metric") != exp.get("metric") or actual.get("op") != exp.get("op"):
        return False
    try:
        return abs(float(actual.get("value")) - float(exp.get("value"))) < 1e-6
    except (TypeError, ValueError):
        return False


def compare_parsed(parsed: dict, expected: dict) -> tuple[dict[str, bool], dict[str, str]]:
    """逐字段对比解析结果与期望，返回 (字段是否通过, 不通过说明)。"""
    skip = set(expected.get("_skip") or [])
    checks: dict[str, bool] = {}
    diffs: dict[str, str] = {}
    for field in CHECK_FIELDS:
        if field in skip or field not in expected:
            continue
        exp = expected[field]
        if field == "date_range":
            act = parsed.get("date_range") or {}
            ok = act.get("start") == exp["start"] and act.get("end") == exp["end"]
            actual_desc = f"{act.get('start')}~{act.get('end')}"
            expect_desc = f"{exp['start']}~{exp['end']}"
        elif field == "filters":
            raw = parsed.get("filters") or {}
            act = {k: list(raw.get(k) or []) for k in ("regions", "cities", "formats", "store_ids")}
            ok = act == exp
            actual_desc, expect_desc = json.dumps(act, ensure_ascii=False), json.dumps(exp, ensure_ascii=False)
        elif field == "condition":
            ok = _condition_equal(parsed.get("condition"), exp)
            actual_desc = json.dumps(parsed.get("condition"), ensure_ascii=False)
            expect_desc = json.dumps(exp, ensure_ascii=False)
        else:
            act = parsed.get(field)
            ok = act == exp
            actual_desc, expect_desc = json.dumps(act, ensure_ascii=False), json.dumps(exp, ensure_ascii=False)
        checks[field] = ok
        if not ok:
            diffs[field] = f"实际 {actual_desc} ≠ 期望 {expect_desc}"
    return checks, diffs


def _rule_parser(query: str, data_end: date) -> tuple[dict, str]:
    parsed, _explicit = parse_with_rules(query, data_end, today=data_end + timedelta(days=1))
    return parsed, "rule"


def _llm_parser_factory(today: date) -> Callable[[str, date], tuple[dict, str]]:
    def _parse(query: str, data_end: date) -> tuple[dict, str]:
        rule_parsed, explicit = parse_with_rules(query, data_end, today=today)
        system, user = build_parse_prompt(query, data_end, today, {"last_parsed": None})
        result = llm_gateway.generate_json(
            "qa_parse", system, user, context=json.dumps({"last_parsed": None}, ensure_ascii=False)
        )
        if result is not None:
            data = extract_json(result.text)
            llm_q = normalize_llm_query(data or {}, data_end, query)
            if llm_q is not None:
                return merge_with_context(llm_q, explicit, None, query), result.provider
        return rule_parsed, "rule_fallback"

    return _parse


def evaluate_dataset(
    items: list[dict],
    data_end: date,
    *,
    mode: str = "rule",
    today: date | None = None,
    parser: Callable[[str, date], tuple[dict, str]] | None = None,
) -> dict:
    """执行评测并返回结构化报告。

    Args:
        items: golden 数据集条目列表
        data_end: 数据截止日（“昨天”）
        mode: rule（本地规则解析）| llm（当前大模型网关）
        today: 当前日期（提示词用，默认模拟数据截止日的次日）
        parser: 自定义解析函数 (query, data_end) -> (parsed, provider)
    """
    today = today or data_end + timedelta(days=1)
    if parser is None:
        parser = _rule_parser if mode == "rule" else _llm_parser_factory(today)

    details: list[dict] = []
    field_totals: Counter[str] = Counter()
    field_passed: Counter[str] = Counter()
    providers: Counter[str] = Counter()
    latencies: list[int] = []
    passed_count = 0
    core_passed_count = 0

    for item in items:
        expected = build_expected(item, data_end)
        t0 = time.perf_counter()
        parsed, provider = parser(item["query"], data_end)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        latencies.append(latency_ms)
        providers[provider] += 1
        checks, diffs = compare_parsed(parsed, expected)
        for field, ok in checks.items():
            field_totals[field] += 1
            if ok:
                field_passed[field] += 1
        item_ok = all(checks.values()) if checks else False
        core_fields = [f for f in CORE_FIELDS if f in checks]
        core_ok = bool(core_fields) and all(checks[f] for f in core_fields)
        passed_count += int(item_ok)
        core_passed_count += int(core_ok)
        details.append({
            "id": item["id"],
            "query": item["query"],
            "category": item.get("category", "general"),
            "passed": item_ok,
            "core_passed": core_ok,
            "parse_mode": provider,
            "checks": checks,
            "diffs": diffs,
            "parsed": parsed,
            "latency_ms": latency_ms,
        })

    total = len(details)

    def pct(num: int, den: int) -> float:
        return round(num / den * 100, 1) if den else 0.0

    field_accuracy = {
        field: {
            "passed": field_passed[field],
            "total": field_totals[field],
            "accuracy": pct(field_passed[field], field_totals[field]),
        }
        for field in CHECK_FIELDS
        if field_totals[field]
    }
    return {
        "mode": mode,
        "data_end": data_end.isoformat(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total": total,
        "passed": passed_count,
        "failed": total - passed_count,
        "accuracy": pct(passed_count, total),
        "core_passed": core_passed_count,
        "core_accuracy": pct(core_passed_count, total),
        "field_accuracy": field_accuracy,
        "providers": dict(providers),
        "fallback_count": int(providers.get("rule_fallback", 0)),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "failures": [d for d in details if not d["passed"]],
        "items": details,
    }


def evaluate_with_db(
    db,
    *,
    mode: str = "rule",
    path: str | Path | None = None,
    limit: int | None = None,
    today: date | None = None,
) -> dict:
    """从数据库读取截止日并执行评测（供脚本与测试共用）。"""
    items = load_golden_set(path)
    if limit:
        items = items[:limit]
    data_end = get_latest_date(db)
    return evaluate_dataset(items, data_end, mode=mode, today=today)
