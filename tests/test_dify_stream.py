"""模拟 Dify 的网络边界，保留真实模型网关、流式接口、权限和日志。"""
from contextlib import contextmanager
import json

import httpx
import pytest

from app.config import settings
from app.models import QaLog
from app.services.llm import LLMGateway


@pytest.mark.parametrize("mode", ["chat", "workflow", "broken", "final_only"])
def test_cloud_stream(client, db, monkeypatch, mode):
    calls = []
    monkeypatch.setattr(settings, "dify_api_key", "offline-key")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid")
    monkeypatch.setattr(LLMGateway, "_detect_dify_mode", lambda self: "chat" if mode == "chat" else "workflow")
    def unexpected(*args, **kwargs):
        raise AssertionError("不应调用阻塞接口")
    monkeypatch.setattr(LLMGateway, "generate_json", unexpected)
    monkeypatch.setattr(LLMGateway, "generate_text", unexpected)

    @contextmanager
    def stream(method, url, **kwargs):
        calls.append(kwargs["json"])
        events = [{"event":"node_started", "data":{"text":"internal"}},
                  {"event":"node_finished", "data":{"node_type":"llm", "elapsed_time":0.23, "inputs":"internal"}},
                  {"event":"agent_thought", "answer":"internal"}]
        for word in ("请核对", "订单。"):
            if mode == "chat":
                events.append({"event":"message", "answer":word})
            elif mode != "final_only":
                events.append({"event":"text_chunk", "data":{"text":word}})
        if mode == "chat":
            events.append({"event":"message_end"})
        elif mode != "broken":
            events.append({"event":"workflow_finished", "data":{"status":"succeeded",
                           "outputs":{"text":"请核对订单。"}}})
        body = "".join("data: "+json.dumps(e)+"\n\n" for e in events)
        yield httpx.Response(200, request=httpx.Request(method,url), content=body,
                             headers={"Content-Type":"text/event-stream"})

    monkeypatch.setattr(httpx, "stream", stream)
    response = client.post("/api/qa/ask", headers={"Accept":"application/x-ndjson"},
        json=dict(query="请结合历史基线解读昨天本店营业额", role="manager",
                  scope=dict(type="store",value="S0001")))
    events = [json.loads(line) for line in response.iter_lines()]
    assert len(calls) == 1 and calls[0]["response_mode"] == "streaming"
    assert "internal" not in response.text and "¥" in events[0]["preview"]
    data = events[-1]["result"]
    assert data["timings"]["parse_calls"] == 0 and data["mode"] == "rule"
    assert data["timings"]["route"] == "store_brief"
    log = db.get(QaLog, data["log_id"])
    if mode == "final_only":
        assert len(events) == 2 and data["timings"]["first_text_ms"] is None
    else:
        assert [e["delta"] for e in events[1:-1]] == ["请核对", "订单。"]
    if mode == "broken":
        assert data["narrative_mode"] == "rule" and "请核对订单。" not in log.answer
    else:
        assert data["narrative_mode"] == "dify"
        assert data["timings"]["dify_node_ms"] == {"llm":230.0}
        assert log.answer == events[0]["preview"] + "\n\n请核对订单。"
