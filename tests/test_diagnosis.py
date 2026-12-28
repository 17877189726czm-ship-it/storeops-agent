"""诊断规则引擎测试：条件校验、条件求值、扫描幂等、范围过滤、规则热更新。"""
from __future__ import annotations

import pytest

from app.services.diagnosis import (
    eval_condition,
    get_rule_by_code,
    get_summary,
    list_records,
    run_diagnosis,
    set_adoption,
    update_rule,
    validate_condition,
)


def test_validate_condition_accepts_valid():
    cond = {"all": [{"metric": "revenue_chg", "op": "<=", "value": -15}, {"metric": "traffic_chg", "op": "<", "value": 0}]}
    validate_condition(cond)
    validate_condition({"all": [{"metric": "waste_rate", "op": "between", "value": [8, 12]}]})


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"all": []},
        {"all": [{"metric": "unknown_metric", "op": "<", "value": 1}]},
        {"all": [{"metric": "revenue_chg", "op": "==", "value": 1}]},
        {"all": [{"metric": "revenue_chg", "op": "<", "value": "高"}]},
        {"all": [{"metric": "waste_rate", "op": "between", "value": [12, 8]}]},
        {"all": [{"metric": "waste_rate", "op": "between", "value": 10}]},
    ],
)
def test_validate_condition_rejects_invalid(bad):
    with pytest.raises(ValueError):
        validate_condition(bad)


def test_eval_condition_all_semantics():
    cond = {"all": [{"metric": "revenue_chg", "op": "<=", "value": -15}, {"metric": "traffic_chg", "op": "<", "value": 0}]}
    assert eval_condition(cond, {"revenue_chg": -20, "traffic_chg": -5}) is True
    assert eval_condition(cond, {"revenue_chg": -20, "traffic_chg": 0}) is False
    assert eval_condition(cond, {"revenue_chg": -10, "traffic_chg": -5}) is False
    assert eval_condition(cond, {"revenue_chg": -20}) is False  # 缺指标 → 不命中
    assert eval_condition({"all": [{"metric": "waste_rate", "op": "between", "value": [8, 12]}]}, {"waste_rate": 10}) is True


def test_run_diagnosis_and_summary_consistency(db, latest_date):
    result = run_diagnosis(db, latest_date)
    assert result["scanned"] == 24
    assert result["records"] == result["flagged_stores"] >= 1

    records = list_records(db, biz_date=latest_date)
    assert len(records) == result["records"]
    assert all(r["biz_date"] == latest_date.isoformat() for r in records)
    assert all(r["severity"] in ("高", "中", "低") for r in records)

    summary = get_summary(db, latest_date)
    assert summary["scanned_stores"] == 24
    assert summary["record_count"] == result["records"]
    assert summary["flagged_stores"] == result["flagged_stores"]
    assert sum(v for v in summary["by_severity_records"].values()) == result["records"]


def test_diagnosis_scope_filters(db, latest_date, any_store):
    region_records = list_records(db, biz_date=latest_date, region=any_store["region"])
    all_records = list_records(db, biz_date=latest_date)
    assert 0 <= len(region_records) <= len(all_records)
    assert all(r["region"] == any_store["region"] for r in region_records)

    scoped = list_records(db, biz_date=latest_date, store_ids=[any_store["id"]])
    assert len(scoped) <= 1
    if scoped:
        assert scoped[0]["store_id"] == any_store["id"]

    summary_scoped = get_summary(db, latest_date, store_ids=[any_store["id"]])
    assert summary_scoped["scanned_stores"] == 1
    assert summary_scoped["record_count"] == len(scoped)


def test_diagnosis_idempotent_runs(db, latest_date):
    first = run_diagnosis(db, latest_date)
    second = run_diagnosis(db, latest_date)
    assert first["records"] == second["records"]
    assert len(list_records(db, biz_date=latest_date)) == second["records"]


def test_rule_update_validation_and_toggle(db, latest_date):
    rules = list_records(db, biz_date=latest_date)
    code = rules[0]["rule_code"] if rules else "R_TRAFFIC_DROP"
    before = get_rule_by_code(db, code)
    assert before is not None

    with pytest.raises(ValueError):
        update_rule(db, code, condition={"all": [{"metric": "bad", "op": "<", "value": 1}]})
    with pytest.raises(ValueError):
        update_rule(db, code, condition={"nope": []})

    try:
        update_rule(db, code, enabled=False)
        assert get_rule_by_code(db, code)["enabled"] is False
    finally:
        update_rule(db, code, enabled=True)
    assert get_rule_by_code(db, code)["enabled"] is True


def test_set_adoption(db, latest_date):
    records = list_records(db, biz_date=latest_date)
    assert records
    rec = records[0]
    try:
        updated = set_adoption(db, rec["id"], True)
        assert updated is not None and updated["adopted"] is True
        updated = set_adoption(db, rec["id"], False)
        assert updated is not None and updated["adopted"] is False
    finally:
        set_adoption(db, rec["id"], True)
