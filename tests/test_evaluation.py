"""Golden 评测集与评测核心逻辑测试。"""
from __future__ import annotations

from datetime import date

import pytest

from app.services.evaluation import (
    build_expected,
    compare_parsed,
    evaluate_dataset,
    evaluate_with_db,
    load_golden_set,
    resolve_expected_date,
)


def test_golden_set_loads_and_covers_all_intents():
    items = load_golden_set()
    assert len(items) >= 40
    intents = {it["expect"]["intent"] for it in items}
    assert intents == {"metric_rank", "metric_compare", "metric_trend", "metric_query", "diagnose", "knowledge", "schedule"}
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids)), "评测用例 id 不能重复"


def test_expected_date_rules():
    data_end = date(2026, 12, 14)  # 周一
    assert resolve_expected_date({"days": [0, 0]}, data_end) == (data_end, data_end)
    assert resolve_expected_date({"days": [6, 0]}, data_end) == (date(2026, 12, 8), data_end)
    assert resolve_expected_date({"last_week": True}, data_end) == (date(2026, 12, 7), date(2026, 12, 13))
    assert resolve_expected_date({"this_month": True}, data_end) == (date(2026, 12, 1), data_end)
    with pytest.raises(ValueError):
        resolve_expected_date({"unknown": 1}, data_end)


def test_build_expected_merges_date_and_skip():
    item = {"query": "q", "expect": {"intent": "metric_trend", "date": {"days": [6, 0]}, "skip": ["limit"]}}
    exp = build_expected(item, date(2026, 12, 14))
    assert exp["date_range"] == {"start": "2026-12-08", "end": "2026-12-14"}
    assert exp["_skip"] == {"limit", "condition", "sort", "rank_by"}


def test_compare_parsed_condition_tolerance_and_filters():
    expected = {
        "intent": "metric_rank",
        "date_range": {"start": "2026-12-14", "end": "2026-12-14"},
        "filters": {"regions": [], "cities": [], "formats": ["商场店"], "store_ids": []},
        "condition": {"metric": "revenue_chg", "op": "<=", "value": -20},
        "_skip": set(),
    }
    parsed = {
        "intent": "metric_rank",
        "date_range": {"start": "2026-12-14", "end": "2026-12-14"},
        "filters": {"regions": [], "cities": [], "formats": ["商场店"], "store_ids": []},
        "condition": {"metric": "revenue_chg", "op": "<=", "value": -20.00000001},
    }
    checks, diffs = compare_parsed(parsed, expected)
    assert all(checks.values()) and not diffs

    parsed["filters"]["formats"] = []
    parsed["condition"]["value"] = -15
    checks, diffs = compare_parsed(parsed, expected)
    assert checks["filters"] is False and checks["condition"] is False
    assert set(diffs) == {"filters", "condition"}


def test_rule_mode_golden_accuracy_is_full():
    """本地规则解析作为兜底，必须在 Golden 集上全部命中（100%）。"""
    items = load_golden_set()
    report = evaluate_dataset(items, date(2026, 12, 14), mode="rule", today=date(2026, 12, 15))
    assert report["total"] == len(items)
    assert report["accuracy"] == 100.0, [f["id"] + ":" + str(f["diffs"]) for f in report["failures"]]
    assert report["core_accuracy"] == 100.0
    assert report["providers"] == {"rule": len(items)}


def test_evaluate_with_db_uses_test_db(client, db, latest_date):
    report = evaluate_with_db(db, mode="rule", limit=5)
    assert report["total"] == 5 and report["data_end"] == latest_date.isoformat()
    assert all(item["latency_ms"] >= 0 for item in report["items"])


def test_evaluate_supports_custom_parser_and_counts_failures():
    items = load_golden_set()[:2]

    def bad_parser(query: str, data_end: date):
        exp = build_expected(items[0], data_end)
        return {
            "intent": "metric_query", "metrics": ["revenue"], "dimension": "none",
            "date_range": {"start": data_end.isoformat(), "end": data_end.isoformat()},
            "filters": {"regions": [], "cities": [], "formats": [], "store_ids": []},
            "condition": None, "sort": "desc", "rank_by": "value", "limit": 5,
        }, "fake"

    report = evaluate_dataset(items, date(2026, 12, 14), parser=bad_parser)
    assert report["providers"] == {"fake": 2}
    assert report["passed"] == 0 and report["failed"] == 2
    assert set(report["failures"][0]["diffs"]) >= {"intent", "condition", "rank_by"}
