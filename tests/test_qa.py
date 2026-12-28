"""经营问数测试：规则解析链路、多轮追问、各类意图执行、范围约束、反馈留痕。"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models import DiagnosisRecord, QaLog, Store
from app.services.diagnosis import run_diagnosis
from app.services.qa import ask, qa_stats, reset_session, submit_feedback


def _scope_group():
    return {"type": "group", "value": ""}


def test_ask_rank_query(db):
    res = ask(db, query="昨天营业额下降超过20%的门店有哪些", session_id="t-rank", role="ops", scope=_scope_group())
    assert res["intent"] == "metric_rank"
    assert res["mode"] == "rule"
    assert res["parsed"]["condition"]["metric"] == "revenue_chg"
    assert "营业额" in res["answer_md"]
    assert res["chart"] is not None and res["chart"].get("series")
    assert res["table"] is not None and len(res["table"]["rows"]) >= 1
    assert res["log_id"] is not None and res["latency_ms"] >= 0


def test_ask_rank_returns_consistent_rows(db):
    res = ask(db, query="昨天营业额下降超过20%的门店有哪些", session_id="t-rank2", role="ops", scope=_scope_group())
    rows = res["table"]["rows"]
    limit = res["parsed"].get("limit") or len(rows)
    assert len(rows) <= limit


def test_ask_followup_keeps_context(db):
    ask(db, query="昨天营业额下降超过20%的门店有哪些", session_id="t-follow", role="ops", scope=_scope_group())
    res = ask(db, query="那华北区呢", session_id="t-follow", role="ops", scope=_scope_group())
    assert res["parsed"]["filters"]["regions"] == ["华北"]
    assert "华北" in res["answer_md"]
    assert "revenue" in res["parsed"]["metrics"]


def test_ask_new_topic_drops_context(db):
    ask(db, query="昨天营业额下降超过20%的门店有哪些", session_id="t-new", role="ops", scope=_scope_group())
    res = ask(db, query="近7天客流趋势怎么样", session_id="t-new", role="ops", scope=_scope_group())
    assert res["parsed"].get("condition") is None
    assert "traffic" in res["parsed"]["metrics"]
    reset_session("t-new")


def test_ask_compare_and_summary(db):
    res = ask(db, query="各区域营业额对比", session_id="t-cmp", role="ops", scope=_scope_group())
    assert res["intent"] in ("metric_compare", "metric_rank")
    assert "营业额" in res["answer_md"]

    res = ask(db, query="昨天整体经营情况怎么样", session_id="t-sum", role="ops", scope=_scope_group())
    assert res["intent"] in ("metric_query", "metric_summary")
    assert "营业额" in res["answer_md"]
    assert res["table"] is not None and len(res["table"]["rows"]) >= 1


def test_ask_diagnose_store(db, latest_date, any_store):
    run_diagnosis(db, latest_date)
    rec = db.scalars(select(DiagnosisRecord).where(DiagnosisRecord.store_id == any_store["id"], DiagnosisRecord.biz_date == latest_date)).first()
    if rec is None:
        rec = db.scalars(select(DiagnosisRecord).where(DiagnosisRecord.biz_date == latest_date).order_by(DiagnosisRecord.id)).first()
    assert rec is not None, "演示数据应至少命中一条诊断记录"
    store = db.get(Store, rec.store_id)
    res = ask(db, query=f"{store.name}昨天为什么下滑", session_id="t-diag", role="ops", scope=_scope_group())
    assert res["intent"] == "diagnose"
    assert store.name in res["answer_md"] or "下滑" in res["answer_md"] or "异常" in res["answer_md"]


def test_ask_knowledge(db):
    res = ask(db, query="损耗率怎么计算", session_id="t-kb", role="ops", scope=_scope_group())
    assert res["intent"] == "knowledge"
    assert len(res["citations"]) >= 1
    assert res["citations"][0]["title"]
    assert "损耗率" in res["answer_md"]


def test_ask_schedule_requires_store_scope(db, any_store):
    res = ask(db, query="明天本店排班怎么安排", session_id="t-sch0", role="ops", scope=_scope_group())
    assert res["intent"] == "schedule"
    assert "门店" in res["answer_md"]

    res = ask(
        db,
        query="明天本店排班怎么安排",
        session_id="t-sch1",
        role="manager",
        scope={"type": "store", "value": any_store["id"]},
    )
    assert res["intent"] == "schedule"
    assert "班次" in res["answer_md"] or "早班" in res["answer_md"]


def test_manager_scope_is_enforced(db, any_store):
    """店长角色即使追问其他区域的门店排名，也只能看到本店数据。"""
    from app.defaults import REGION_CITIES

    other_region = next(r for r in REGION_CITIES if r != any_store["region"])
    res = ask(
        db,
        query=f"{other_region}区昨天营业额最高的门店是哪几家",
        session_id="t-mgr",
        role="manager",
        scope={"type": "store", "value": any_store["id"]},
    )
    assert res["scope_note"] and "门店" in res["scope_note"]
    assert "仅可查看本门店" in res["answer_md"]
    assert res["parsed"]["filters"]["store_ids"] == [any_store["id"]]
    assert res["parsed"]["filters"]["regions"] == []
    if res["table"]:
        assert all(row.get("store_id", any_store["id"]) == any_store["id"] for row in res["table"]["rows"])


def test_feedback_and_stats(db):
    res = ask(db, query="昨天整体经营情况怎么样", session_id="t-fb", role="ops", scope=_scope_group())
    updated = submit_feedback(db, res["log_id"], "up")
    assert updated is not None and updated["feedback"] == "up"
    rec = db.get(QaLog, res["log_id"])
    assert rec is not None and rec.feedback == "up"
    try:
        stats = qa_stats(db)
        assert stats["total"] >= 1
        assert 0 <= stats["hit_rate"] <= 100
    finally:
        rec.feedback = None
        db.commit()
