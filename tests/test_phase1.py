"""第一阶段回归。测试只使用临时数据库和模拟外部调用。"""
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.config import settings
from app.models import DailyMetric, DiagnosisArchive, DiagnosisRecord, DiagnosisRule, QaLog, Store
from app.services import diagnosis, qa, scheduling, wecom
from app.services.metrics import get_baseline_same_weekday


def test_push_retry_preserves_last_success(db, any_store, monkeypatch):
    adv = scheduling.generate_advice(db, any_store["id"], use_llm=False)
    monkeypatch.setattr(settings, "wecom_webhook_url", "https://example.invalid")
    post = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(wecom.httpx, "post", post)
    failed = scheduling.push_advice(db, adv["id"])
    assert failed["message"]["status"] == "失败"
    assert not failed["advice"]["pushed"] and failed["advice"]["pushed_at"] is None
    post.side_effect = None
    post.return_value.json.return_value = {"errcode": 0}
    sent = scheduling.push_advice(db, adv["id"])["advice"]
    assert sent["pushed"] and sent["pushed_at"]
    post.return_value.json.return_value = {"errcode": 1}
    retry = scheduling.push_advice(db, adv["id"])
    assert retry["message"]["status"] == "失败"
    assert retry["advice"]["pushed_at"] == sent["pushed_at"]


@pytest.mark.parametrize("adopted", [True, False])
def test_rescan_preserves_decision(db, latest_date, adopted):
    rec = db.scalars(select(DiagnosisRecord).filter_by(biz_date=latest_date)).first()
    key = rec.id
    diagnosis.set_adoption(db, key, adopted)
    diagnosis.run_diagnosis(db, latest_date, store_id=rec.store_id)
    db.expire_all()
    saved = db.get(DiagnosisRecord, key)
    assert saved.adopted is adopted
    assert saved.status == ("已采纳" if adopted else "已忽略")


@pytest.mark.parametrize("scope", [{}, {"type": "region", "value": "华北"},
                                    {"type": "store", "value": "missing"}])
def test_manager_requires_store(client, scope):
    response = client.post("/api/qa/ask", json={"role": "manager", "scope": scope, "query": "昨天全国营业额是多少"})
    assert response.status_code == 403


def test_rescan_archives_resolved_decision(db, latest_date):
    rec = db.scalars(select(DiagnosisRecord).filter_by(biz_date=latest_date)).first()
    sid, code = rec.store_id, rec.rule_code
    diagnosis.set_adoption(db, rec.id, True)
    rule = db.scalar(select(DiagnosisRule).filter_by(code=code))
    try:
        rule.enabled = False
        db.flush()
        diagnosis.run_diagnosis(db, latest_date, store_id=sid)
        archived = db.scalar(select(DiagnosisArchive).filter_by(store_id=sid, rule_code=code))
        assert archived.adopted and json.loads(archived.snapshot)["status"] == "已采纳"
        assert not db.scalar(select(DiagnosisRecord).filter_by(store_id=sid, biz_date=latest_date, rule_code=code))
    finally:
        rule.enabled = True
        db.flush()
        diagnosis.run_diagnosis(db, latest_date, store_id=sid)


def test_manager_group_request_is_scoped(db, any_store):
    scope = {"type": "store", "value": any_store["id"]}
    result = qa.ask(db, query="昨天全国营业额是多少", role="manager", scope=scope)
    assert result["parsed"]["filters"]["store_ids"] == [any_store["id"]]
    assert "仅可查看本门店" in result["scope_note"]
    assert "全部门店" not in result["answer_md"]


@pytest.mark.parametrize("word,offset", [("今天", 1), ("昨天", 0)])
def test_stale_data_and_wrong_model_date(db, latest_date, monkeypatch, word, offset):
    stale = latest_date - timedelta(days=2)
    monkeypatch.setattr(qa, "get_latest_date", lambda db: stale)
    gateway = Mock(active_provider="dify")
    gateway.generate_json.return_value = Mock(provider="dify", text=json.dumps({
        "intent": "metric_query", "metrics": ["revenue"],
        "date_range": {"start": str(stale), "end": str(stale)}}))
    res = qa.ask(db, query=word + "营业额", gateway=gateway)
    assert res["mode"] == "dify"
    assert res["parsed"]["date_range"]["end"] == str(latest_date + timedelta(days=offset))
    assert not res["hit"] and "尚未同步" in res["answer_md"] and str(stale) in res["answer_md"]
    gateway.generate_text.assert_not_called()


@pytest.mark.parametrize("change", [False, True])
def test_ranking_before_diagnosis(db, latest_date, change):
    rows = db.scalars(select(DailyMetric).filter_by(biz_date=latest_date)).all()
    if change:
        baseline, _ = get_baseline_same_weekday(db, latest_date)
        expected = min(rows, key=lambda r: float(r.revenue) / baseline[r.store_id]["revenue"])
        question = "昨天营业额下降最多的门店为什么下滑？"
    else:
        expected = min(rows, key=lambda r: r.revenue)
        question = "哪家店昨天营业额低、为什么"
    gateway = Mock(active_provider="dify")
    answer = qa.ask(db, query=question, gateway=gateway)
    gateway.generate_json.assert_not_called()
    gateway.generate_text.assert_not_called()
    assert answer["parsed"]["filters"]["store_ids"] == [expected.store_id]
    assert answer["hit"] and "主因定位" in answer["answer_md"]
    assert db.get(Store, expected.store_id).name in answer["answer_md"].splitlines()[0]


@pytest.mark.parametrize("query,hint", [("给我查火星的天气", "经营指标"), ("2月30日营业额", "日期无效"),
                                        ("13月1日营业额", "日期无效"), ("2026-02-29营业额", "日期无效")])
def test_invalid_questions_do_not_count_as_hits(client, db, query, hint):
    response = client.post("/api/qa/ask", json={"query": query})
    assert response.status_code == 200
    res = response.json()
    assert not res["hit"] and hint in res["answer_md"] and res["table"] is None
    assert db.get(QaLog, res["log_id"]).hit is False


@pytest.mark.parametrize("offset", [-1, 0, 1, 21, 22])
def test_schedule_window(client, latest_date, any_store, offset):
    day = str(latest_date + timedelta(days=offset))
    valid = 1 <= offset <= 21
    result = client.post("/api/schedule/advice", json={"store_id": any_store["id"], "date": day})
    assert result.status_code == (200 if valid else 400)
    chat = client.post("/api/qa/ask", json={"query": day + "本店排班建议", "role": "manager",
                                            "scope": {"type": "store", "value": any_store["id"]}})
    assert chat.json()["hit"] is valid
