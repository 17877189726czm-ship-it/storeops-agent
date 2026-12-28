import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
resolve, save, validate, rank, parse, diag, schedule, inventory = [
    runpy.run_path(str(ROOT / name))["main"] for name in (
        "12A_resolve.py", "12C_save.py", "02_validate_params.py", "05C_mock_metrics.py",
        "05D_parse_metrics.py", "06A_mock_diagnosis.py", "07A_mock_schedule.py", "08A_mock_inventory.py")]
AUTH = ("ops", "region", "华东")
DATES = ("2026-12-18", "2026-12-17")


def checked(q, intent, **kw):
    model = dict(intent=intent, tasks=[intent], metrics=["revenue"],
                 permission_conflict=False, need_clarification=False)
    model.update(kw)
    out = validate(json.dumps(model), q, *AUTH, *DATES)
    assert out["status"] == "ok"
    return out["params"]


def first():
    p = checked("昨天华东区哪家店营业额降幅最大", "metric_rank", dimension="store",
                date_start=DATES[1], date_end=DATES[1], rank_by="change", sort="asc", limit=1)
    out = parse(**rank("ok", "rank", "{}", "", p))
    assert out["store_id"] == "S0013" and "40.0%" in out["answer"]
    return save(p, *DATES, out["store_id"], out["status"])["next_memory"]


def test_chain():
    state = first()
    for q, intent, tool, fields in [
        ("为什么下降？", "diagnose", diag, dict(date_start=DATES[1], date_end=DATES[1])),
        ("那明天应该安排多少人？", "schedule", schedule, {}),
        ("备货呢？", "inventory", inventory, dict(target_date="2026-12-19"))]:
        out = resolve(q, state, *AUTH, *DATES)
        assert "S0013" in out["resolved_query"] and out["blank"] == ""
        if intent == "inventory":
            assert "2026-12-19" in out["resolved_query"]
        p = checked(out["resolved_query"], intent, store_id="S0013", **fields)
        assert tool(p)["status_code"] == 200
        state = save(p, *DATES)["next_memory"]
    assert "后天" in resolve("那后天排班呢？", state, *AUTH, *DATES)["resolved_query"]
    assert "2026-12-19" not in resolve("库存呢", state, *AUTH, *DATES)["resolved_query"]


@pytest.mark.parametrize("intent", ["diagnose", "review"])
def test_direct_inventory_after_analysis(intent):
    q = resolve("为什么下降？", first(), *AUTH, *DATES)["resolved_query"]
    p = checked(q, intent, date_start=DATES[1], date_end=DATES[1])
    tool = diag if intent == "diagnose" else runpy.run_path(str(ROOT / "09A_mock_review.py"))["main"]
    assert tool(p)["status_code"] == 200
    state = save(p, *DATES)["next_memory"]
    query = resolve("备货呢？", state, *AUTH, *DATES)["resolved_query"]
    assert query == "请给 S0013 生成明天的备货建议"
    request = checked(query, "inventory", metrics=[])
    assert json.loads(request)["target_date"] == "2026-12-19"
    result = inventory(request)
    assert result["status_code"] == 200
    assert json.loads(result["body"])["data"]["orders"] == 406


def test_region_review_no_store():
    p = checked("生成华东区昨日报告", "review")
    assert save(p, *DATES)["next_memory"] == ""


@pytest.mark.parametrize("q", ["S0007明天排班", "客单价怎么算？", "查询华南区库存", "诊断S001昨天异常"])
def test_no_override(q):
    assert resolve(q, first(), *AUTH, *DATES)["resolved_query"] == q


def test_reset():
    q = "为什么下降？"
    for mem, auth, dates in [
        (first(), ("manager", "store", "S0001"), DATES),
        (first(), ("ops", "region", "华南"), DATES),
        (first(), AUTH, ("2026-12-19", DATES[1])),
        ("{", AUTH, DATES), ("", AUTH, DATES)]:
        assert resolve(q, mem, *auth, *dates)["resolved_query"] == q


def test_multi_and_failed():
    p = checked("昨天华东区哪家店营业额下降最多，为什么", "multi_task",
                tasks=["metric_rank", "diagnose"], rank_by="change", sort="asc",
                date_start=DATES[1], date_end=DATES[1])
    assert save(p, *DATES, "S0013", "stop")["next_memory"] == ""
    assert save(p, *DATES, "", "ok")["next_memory"] == ""
    assert json.loads(save(p, *DATES, "S0013")["next_memory"])["store"] == "S0013"


def test_legacy():
    p = dict(date=DATES[1], region="华东", metrics=["revenue"])
    out = parse(**rank("ok", "query", json.dumps(p), ""))
    assert "16,000" in out["answer"] and out["store_id"] == ""
    assert parse(**rank("error", "query", "", "失败"))["store_id"] == ""


@pytest.mark.parametrize("fields", [
    {"limit": 5}, {"dimension": "region"}, {"rank_by": "value"}, {"metrics": ["traffic"]},
    {"date_start": "2026-12-11"}, {"region": "华南"}, {"date_end": "2026-12-19"},
])
def test_no_false_rank_memory(fields):
    p = dict(intent="metric_rank", tasks=["metric_rank"], permission_conflict=False,
             role="ops", scope_type="region", scope_value="华东", region="华东",
             dimension="store", rank_by="change", sort="asc", limit=1,
             date_start=DATES[1], date_end=DATES[1], metrics=["revenue"])
    p.update(fields)
    assert save(json.dumps(p), *DATES, "S0013", "ok")["next_memory"] == ""


@pytest.mark.parametrize("kind", ["rank", "query", "trend"])
def test_no_store_from_aggregate_or_list(kind):
    body = dict(date=DATES[1], start_date=DATES[1], region="华东", metrics=["revenue"], dimension="none")
    if kind == "rank":
        body.update(dimension="store", rank_by="value", sort="desc", limit=5)
    if kind == "trend":
        body.update(start_date="2026-12-11")
    p = checked("华东营业额", "metric_" + kind, **body)
    result = parse(**rank("ok", kind, json.dumps(body), "", p))
    assert result["status"] == "ok" and result["store_id"] == ""
    assert save(p, *DATES, result["store_id"], result["status"])["next_memory"] == ""


@pytest.mark.parametrize("q", ["为什么下降？", "备货呢？", "那明天怎么排班？", "库存呢？"])
def test_retry_only_once(q):
    initial = resolve(q, first(), *AUTH, *DATES)
    # 模拟 12B 覆盖后模型超时，12D 没有执行。
    retry = resolve(q.rstrip("？"), initial["retry_memory"], *AUTH, *DATES)
    assert retry["resolved_query"] == initial["resolved_query"]
    assert "S0013" in retry["resolved_query"] and retry["retry_memory"] == ""
    assert resolve(q, retry["retry_memory"], *AUTH, *DATES)["resolved_query"] == q


@pytest.mark.parametrize("q", ["排班呢？", "客单价怎么算", "S0007备货呢", "查询华南区", "为什么下降？"])
def test_pending_cannot_change_question(q):
    pending = resolve("备货呢？", first(), *AUTH, *DATES)["retry_memory"]
    out = resolve(q, pending, *AUTH, *DATES)
    assert out["resolved_query"] == q and out["retry_memory"] == ""


def test_retry_boundaries_and_commit():
    q = "备货呢？"
    pending = resolve(q, first(), *AUTH, *DATES)["retry_memory"]
    assert json.loads(pending)["retry_query"] == "备货呢"
    for auth, dates in [(("ops", "region", "华南"), DATES),
                        (("manager", "store", "S0001"), DATES),
                        (AUTH, ("2026-12-19", DATES[1])), (AUTH, (DATES[0], DATES[0]))]:
        out = resolve(q, pending, *auth, *dates)
        assert out["resolved_query"] == q and out["retry_memory"] == ""
    retry = resolve(q, pending, *AUTH, *DATES)
    p = checked(retry["resolved_query"], "inventory", metrics=[])
    assert inventory(p)["status_code"] == 200
    saved = save(p, *DATES)["next_memory"]
    assert "retry_query" not in json.loads(saved)
    assert "2026-12-19" in resolve("排班呢", saved, *AUTH, *DATES)["resolved_query"]
    assert resolve(q, retry["blank"], *AUTH, *DATES)["resolved_query"] == q
