import json
from unittest.mock import Mock

import httpx
import pytest
from pydantic import ValidationError

from app.config import settings
from app.services import knowledge, qa, workflow_gateway as gateway
from app.services.nlu import QueryOutput, parse_with_rules
from app.services.tool_executor import REGISTRY, TOOLS
from scripts.eval_phase4 import EVIDENCE


def run(client, query, **extra):
    response = client.post("/api/workflows/run", json=dict(query=query, **extra))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("question,expected", EVIDENCE.items())
def test_evidence(db, question, expected):
    docs = knowledge.search_docs(db, question)
    assert expected in docs[0]["snippet"]
    assert docs[0]["retrieval"] == "hybrid" and docs[0]["chunk_id"]
    assert len({d["id"] for d in docs}) == len(docs)
    assert all(d["snippet"] in d["content"] for d in docs)


def test_refresh_index(db):
    assert knowledge.search_docs(db, "火星旅游攻略") == []
    doc = knowledge.KnowledgeDoc(title="火星旅游攻略", tags="旅游", doc_type="演示", content="火星旅行仅为测试。")
    db.add(doc)
    db.flush()
    assert knowledge.search_docs(db, "火星旅游攻略")[0]["id"] == doc.id
    db.rollback()
    assert knowledge.search_docs(db, "火星旅游攻略") == []
    assert all(0 < len(c) <= 210 for c in knowledge.chunks("房"*500))


def test_ranked_session(client):
    first = run(client, "昨天华东区营业额最高的3家店")
    sid = first["session_id"]
    second = run(client, "第二家为什么营业额下滑", session_id=sid)
    store = second["parsed"]["selected_store"]
    assert second["hit"] and store
    assert second["parsed"]["date_range"] == first["parsed"]["date_range"]
    schedule = run(client, "这家店明天怎么排班", session_id=sid)
    assert schedule["parsed"]["selected_store"] == store
    assert schedule["parsed"]["tasks"] == ["schedule"] and schedule["hit"]
    assert not run(client, "第九家库存", session_id=sid)["hit"]
    assert not run(client, "这家店库存如何", session_id=sid, scope=dict(type="region",value="华南"))["hit"]
    assert not run(client, "这家店库存如何")["hit"]
    assert not run(client, "明天营业额")["hit"]


def test_followup_change_region(client):
    first = run(client, "华东昨天客流最高的3家门店")
    result = run(client, "那华南呢", session_id=first["session_id"])
    p = result["parsed"]
    assert p["filters"]["regions"] == ["华南"] and p["metrics"] == ["traffic"]
    assert p["tasks"] == ["rank"] and p["limit"] == 3


def test_forecast_uses_selected_store(client):
    result = run(client, "预测S0001明天客流和营业额")
    assert result["parsed"]["tasks"] == ["forecast"]
    assert result["hit"] and "预测值" in result["answer_md"]
    assert result["steps"][-1]["store_id"] == "S0001"
    assert not run(client, "预测明天客流")["hit"]


@pytest.mark.parametrize("bad", [
    {"limit":True}, {"limit":"3"}, {"limit":0}, {"url":"http://example.invalid"},
    {"metrics":["invalid"]}, {"date_range":{"start":"2026-02-30","end":"2026-03-01"}},
    {"condition":{"metric":"orders","op":"<","value":False}},
])
def test_strict_query(bad, latest_date):
    p, _ = parse_with_rules("昨天营业额", latest_date)
    p["date_range"].pop("label")
    QueryOutput.model_validate(p)
    with pytest.raises(ValidationError):
        QueryOutput.model_validate({**p, **bad})


def test_qa_repairs_invalid_response(db, latest_date):
    model = Mock(active_provider="dify")
    p, _ = parse_with_rules("昨天营业额", latest_date)
    p["date_range"].pop("label")
    model.generate_json.side_effect = [Mock(text='{"limit":true}'), Mock(text=json.dumps(p),provider="dify")]
    model.generate_text.return_value = None
    result = qa.ask(db, query="昨天营业额", gateway=model)
    assert result["mode"]=="dify" and model.generate_json.call_count==2


def test_mock_cloud_metrics(client, monkeypatch):
    monkeypatch.setattr(settings, "workflow_cloud_enabled", True)
    monkeypatch.setattr(settings, "dashscope_api_key", "offline-test-key")
    monkeypatch.setattr(settings, "workflow_attempts", 2)
    requests = []
    replies = iter(['{"tasks":["delete"]}', '{"tasks":["query"]}', '{"evidence":[0]}'])

    def fake(url, **kwargs):
        requests.append(kwargs["json"])
        return httpx.Response(200, request=httpx.Request("POST",url),
            json={"usage":{"total_tokens":17},"choices":[{"message":{"content":next(replies)}}]})

    monkeypatch.setattr(httpx, "post", fake)
    result = client.post("/api/workflows/run?local_only=false",json={"query":"昨天营业额"}).json()
    assert result["mode"] == "qwen" and result["hit"]
    assert "additionalProperties" in requests[0]["messages"][0]["content"]
    assert "correction" in requests[1]["messages"][1]["content"]
    assert result["steps"][0]["status"] == "failed"
    assert result["steps"][1]["repair"]
    assert "offline-test-key" not in str(result)
    stats = client.get("/api/workflows/stats").json()["model"]
    assert stats["calls"] >= 3 and stats["retries"] >= 1 and stats["reported_tokens"] >= 51


@pytest.mark.parametrize("code,attempts", [(401,1),(429,1),(503,2),(None,2)])
def test_network_fallback(monkeypatch, code, attempts):
    monkeypatch.setattr(settings,"dify_base_url","https://example.invalid")
    monkeypatch.setattr(settings,"dify_api_key","test")
    monkeypatch.setattr(settings,"workflow_attempts",2)
    def fake(url, **kwargs):
        if not code:
            raise httpx.ReadTimeout("private body")
        return httpx.Response(code,request=httpx.Request("POST",url))
    monkeypatch.setattr(httpx,"post",fake)
    trace=[]
    assert gateway.choose("plan",{},gateway.Plan,trace,lambda _:True) == (None,"rule")
    assert len(trace)==attempts and "private body" not in str(trace)


def test_registry(client):
    assert len(TOOLS)==len(set(TOOLS))==len(REGISTRY)
    assert all("/api/tools/"+name in client.app.openapi()["paths"] for name in TOOLS)
    with pytest.raises(ValidationError):
        gateway.Plan(tasks=["rank","rank"])
    with pytest.raises(ValidationError):
        gateway.Plan(tasks=["diagnosis","rank"])
