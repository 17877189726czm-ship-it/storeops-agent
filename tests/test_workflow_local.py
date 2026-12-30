"""本地编排端到端测试，使用 conftest 的独立 SQLite 库。"""
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models import DailyMetric
from app.services import workflows


def ask(client, query, **fields):
    r = client.post("/api/workflows/run", json=dict(query=query, **fields))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("number", range(1, 11))
@pytest.mark.parametrize("question,task", [
    ("昨天{}营业额是多少", "query"),
    ("{}近7天客流趋势", "trend"),
    ("{}上周与上上周的营业额对比", "compare"),
    ("{}近7天客单价环比", "compare"),
    ("诊断{}昨天营业额下降原因", "diagnosis"),
    ("{}明天排班建议", "schedule"),
    ("查询{}当前库存", "inventory"),
    ("{}上周经营复盘", "review"),
    ("{}明天排班和备货", "schedule"),
    ("昨天{}的订单数和翻台率", "query"),
])
def test_store_matrix(client, number, question, task):
    store = f"S{number:04d}"
    result = ask(client, question.format(store))
    assert result["parsed"]["tasks"] == [task]
    assert result["status"] == "success", result["answer_md"]
    assert result["parsed"]["selected_store"] == store
    assert result["steps"][-1]["store_id"] == store
    assert result["steps"][-1]["status"] == "success"
    if task == "schedule":
        assert "建议采购" in result["answer_md"] and "当前" in result["answer_md"]


def test_chain_feedback_and_followup(client, monkeypatch):
    before = client.get("/api/workflows/stats").json()
    def forbidden(*args, **kwargs):
        pytest.fail("本地模式不应访问模型或云检索")
    monkeypatch.setattr(workflows, "choose", forbidden)
    monkeypatch.setattr(workflows, "retrieve", forbidden)
    monkeypatch.setattr(settings, "workflow_dataset_id", "test")
    monkeypatch.setattr(settings, "workflow_dataset_key", "test")
    result = ask(client, "昨天华东区营业额最低的店是哪家，为什么？给出明天排班备货建议，再生成复盘")
    tasks = ["rank", "diagnosis", "schedule", "review"]
    assert result["parsed"]["tasks"] == tasks and result["hit"]
    store = result["parsed"]["selected_store"]
    assert store and [s["store_id"] for s in result["steps"] if s["step"] in tasks] == [store]*4
    sid = result["session_id"]
    follow = ask(client, "这家店库存如何", session_id=sid)
    assert follow["parsed"]["selected_store"] == store and follow["hit"]
    assert client.post(f"/api/qa/logs/{result['log_id']}/feedback", json={"feedback":"up"}).is_success
    recent = client.get("/api/workflows/runs").json()
    assert next(i for i in recent if i["id"] == result["workflow_id"])["feedback"] == "up"
    after = client.get("/api/workflows/stats").json()
    assert after["total"] == before["total"] + 2
    assert after["feedback_count"] == before["feedback_count"] + 1
    assert after["counts"]["success"] == before["counts"]["success"] + 2
    client.post(f"/api/qa/sessions/{sid}/reset")
    assert not ask(client, "这家店明天排班", session_id=sid)["hit"]


@pytest.mark.parametrize("query", ["S0002昨天营业额", "华东和华南的营业额", "S0001和S0002库存", "S99999库存"])
def test_block_mixed_scope(client, query):
    r = client.post("/api/workflows/run", json=dict(query=query, scope=dict(type="region", value="华东")))
    assert r.status_code == 403


def test_week_compare(client, db, latest_date, monkeypatch):
    monkeypatch.setattr(settings, "workflow_scope", "store:S0001")
    monkeypatch.setattr(settings, "workflow_tools_key", "temporary-test")
    end = latest_date - timedelta(days=latest_date.weekday()+1)
    url = "/api/tools/metrics/compare"
    payload = dict(date=str(end), start_date=str(end-timedelta(days=6)), metrics=["revenue","avg_ticket"])
    assert client.post(url, json=payload).status_code == 401
    headers = {"Authorization":"Bearer temporary-test"}
    data = client.post(url, json=payload, headers=headers).json()["data"]
    for key, shift in [("previous",7), ("current",0)]:
        last = end - timedelta(days=shift)
        total, count = db.execute(select(func.sum(DailyMetric.revenue),func.sum(DailyMetric.orders))
            .where(DailyMetric.store_id=="S0001",DailyMetric.biz_date.between(last-timedelta(days=6),last))).one()
        assert data["facts"][key]["revenue"] == pytest.approx(float(total), abs=0.01)
        assert data["facts"][key]["avg_ticket"] == pytest.approx(float(total)/count, abs=0.01)
    assert len(data["table"]["rows"]) == 2 and data["chart"]
    payload.update(start_date=str(latest_date-timedelta(days=40)),date=str(latest_date))
    assert client.post(url, json=payload, headers=headers).status_code == 422


def test_knowledge_and_ambiguous_input(client):
    assert ask(client, "门店巡店标准是什么")["citations"]
    for query in ["帮我查一下","写一首诗","昨天营业额最低的3家门店，为什么","明天排班","2026-02-30营业额"]:
        assert not ask(client, query)["hit"], query


def test_export_knowledge(tmp_path):
    from scripts.export_workflow_knowledge import export, KNOWLEDGE_DOCS
    files = export(tmp_path)
    assert len(files) == len(KNOWLEDGE_DOCS) > 0
    for file, doc in zip(files, KNOWLEDGE_DOCS):
        content = file.read_text(encoding="utf-8")
        assert doc["title"] in content and doc["content"].strip() in content


@pytest.mark.parametrize("partial", [False, True])
def test_incomplete_schedule_does_not_expose_internal_fields(client, monkeypatch, partial):
    execute = workflows.execute

    def missing_schedule(db, tool, *args, **kwargs):
        if tool == "schedule":
            raise KeyError("private-field")
        return execute(db, tool, *args, **kwargs)

    monkeypatch.setattr(workflows, "execute", missing_schedule)
    query = "昨天S0001营业额是多少，明天怎么排班" if partial else "S0001明天排班建议"
    result = ask(client, query)
    assert result["status"] == ("partial" if partial else "failed")
    assert result["steps"][-1]["error"] == "KeyError"
    assert "返回数据不完整" in result["answer_md"]
    assert "private-field" not in str(result)
    assert ("¥" in result["answer_md"]) == partial
