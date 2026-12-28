"""自然语言解析层测试：时间、指标、过滤条件、意图与多轮上下文。"""
from __future__ import annotations

from datetime import date, timedelta

from app.services.nlu import (
    cn_to_int,
    detect_metrics,
    is_followup_query,
    merge_with_context,
    normalize_llm_query,
    parse_with_rules,
    resolve_time_range,
)

DATA_END = date(2026, 12, 14)


def test_cn_to_int():
    assert cn_to_int("三") == 3
    assert cn_to_int("十五") == 15
    assert cn_to_int("二十") == 20
    assert cn_to_int("两") == 2
    assert cn_to_int("abc") is None


def test_resolve_time_range_relative_days():
    today = DATA_END + timedelta(days=3)
    s, e, label, explicit = resolve_time_range("昨天", DATA_END, today=today)
    assert (s, e) == (today - timedelta(days=1),) * 2
    assert label == "昨天" and explicit is True

    s, e, label, _ = resolve_time_range("今天", DATA_END, today=today)
    assert (s, e) == (today, today)
    assert label == "今天"

    s, e, _, _ = resolve_time_range("前天", DATA_END, today=today)
    assert (s, e) == (today - timedelta(days=2),) * 2

    s, e, label, _ = resolve_time_range("近7天", DATA_END)
    assert e == DATA_END and (e - s).days == 6 and label == "近7天"


def test_resolve_time_range_last_week_and_month():
    s, e, _, _ = resolve_time_range("上周", DATA_END)
    assert (e - s).days == 6 and e < DATA_END
    s, _, _, _ = resolve_time_range("本月", DATA_END)
    assert s == date(2026, 12, 1)


def test_detect_metrics():
    assert detect_metrics("昨天营业额和客单价怎么样") == ["revenue", "avg_ticket"]
    assert "traffic" in detect_metrics("客流下降的门店")


def test_parse_rank_condition():
    parsed, explicit = parse_with_rules("昨天营业额下降超过20%的门店有哪些", DATA_END, today=date(2026, 12, 15))
    assert parsed["intent"] == "metric_rank"
    assert "revenue" in parsed["metrics"]
    cond = parsed["condition"]
    assert cond["metric"] == "revenue_chg"
    assert cond["op"] == "<="
    assert cond["value"] == -20.0
    assert parsed["date_range"]["start"] == "2026-12-14"
    assert explicit.get("time") is True


def test_parse_diagnose_intent():
    parsed, _ = parse_with_rules("昨天为什么下滑这么多", DATA_END)
    assert parsed["intent"] == "diagnose"
    parsed, _ = parse_with_rules("本店昨天异常原因是什么", DATA_END)
    assert parsed["intent"] == "diagnose"


def test_parse_schedule_intent():
    parsed, _ = parse_with_rules("明天本店排班怎么安排", DATA_END)
    assert parsed["intent"] == "schedule"
    parsed, _ = parse_with_rules("后天要备多少牛肉", DATA_END)
    assert parsed["intent"] == "schedule"


def test_parse_knowledge_intent():
    parsed, _ = parse_with_rules("损耗率的口径是什么", DATA_END)
    assert parsed["intent"] == "knowledge"
    parsed, _ = parse_with_rules("门店折扣审批有什么规定", DATA_END)
    assert parsed["intent"] == "knowledge"


def test_parse_region_filter():
    parsed, _ = parse_with_rules("华东区昨天营业额最高的是哪几家", DATA_END)
    assert parsed["filters"]["regions"] == ["华东"]
    assert parsed["intent"] in ("metric_rank", "metric_query")


def test_followup_context_override_region():
    first, _ = parse_with_rules("昨天营业额下降超过20%的门店有哪些", DATA_END)
    follow, explicit = parse_with_rules("那华东区呢", DATA_END)
    assert is_followup_query("那华东区呢", explicit) is True
    merged = merge_with_context(follow, explicit, first, "那华东区呢")
    assert merged["metrics"] == first["metrics"]
    assert merged["filters"]["regions"] == ["华东"]
    assert merged["date_range"]["start"] == first["date_range"]["start"]


def test_new_question_does_not_inherit_context():
    first, _ = parse_with_rules("昨天营业额下降超过20%的门店有哪些", DATA_END)
    nxt, explicit = parse_with_rules("上周客流趋势怎么样", DATA_END)
    assert is_followup_query("上周客流趋势怎么样", explicit) is False
    merged = merge_with_context(nxt, explicit, first, "上周客流趋势怎么样")
    assert merged["condition"] is None
    assert "traffic" in merged["metrics"]


def test_normalize_llm_query_defaults_date_when_query_has_no_time_signal():
    # 模型把“各区域客单价对比”擅自解析成近 7 天 → 无时间表述时护栏拉回默认（数据截止日当天）
    llm_out = {
        "intent": "metric_compare", "metrics": ["avg_ticket"], "dimension": "region",
        "date_range": {"start": "2026-12-08", "end": "2026-12-14"},
        "filters": {}, "condition": None, "sort": "desc", "rank_by": "value", "limit": 10,
    }
    q = normalize_llm_query(llm_out, DATA_END, "各区域客单价对比")
    assert q["date_range"]["start"] == q["date_range"]["end"] == "2026-12-14"
    # 趋势类无时间表述默认近 7 天
    q2 = normalize_llm_query({**llm_out, "intent": "metric_trend", "dimension": "date"}, DATA_END, "客流走势")
    assert (q2["date_range"]["start"], q2["date_range"]["end"]) == ("2026-12-08", "2026-12-14")
    # 问题里确实有时间表述时保留模型给出的日期
    q3 = normalize_llm_query(llm_out, DATA_END, "上上周各区域客单价对比")
    assert q3["date_range"]["start"] == "2026-12-08"
    # 不传 query（旧调用方式）不做默认日期护栏
    q4 = normalize_llm_query(llm_out, DATA_END)
    assert q4["date_range"]["start"] == "2026-12-08"
