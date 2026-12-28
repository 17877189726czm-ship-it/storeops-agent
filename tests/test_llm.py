"""大模型网关单元测试：Dify 提示词合并回归。"""
from __future__ import annotations

from app.services.llm import LLMGateway, extract_json


def test_compose_dify_prompt_merges_system_user_and_context() -> None:
    """Dify 只读取 context 一个变量，system / user / 补充上下文都必须合并进去。"""
    prompt = LLMGateway._compose_dify_prompt("SYSTEM-RULES", "QUESTION", '{"last_parsed": null}')
    assert "SYSTEM-RULES" in prompt
    assert "QUESTION" in prompt
    assert '{"last_parsed": null}' in prompt
    assert prompt.index("SYSTEM-RULES") < prompt.index("QUESTION") < prompt.index("last_parsed")


def test_compose_dify_prompt_avoids_duplicate_context() -> None:
    """facts 已在 user 文本中时不再重复追加，避免浪费 token。"""
    prompt = LLMGateway._compose_dify_prompt("SYS", "草稿\n事实JSON", "事实JSON")
    assert prompt.count("事实JSON") == 1


def test_generate_json_sends_full_prompt_to_dify(monkeypatch) -> None:
    """回归：此前 Dify 只收到 context（last_parsed JSON），结构化解析必然失败。"""
    gw = LLMGateway()
    monkeypatch.setattr(LLMGateway, "dify_configured", property(lambda self: True))
    monkeypatch.setattr(LLMGateway, "qwen_configured", property(lambda self: False))
    captured: dict[str, str] = {}

    def fake_call(task: str, query: str, context: str) -> str:
        captured.update(task=task, query=query, context=context)
        return '{"intent": "metric_rank"}'

    monkeypatch.setattr(gw, "_call_dify", fake_call)
    res = gw.generate_json("qa_parse", "SYSTEM-RULES", "QUESTION", context='{"last_parsed": null}')

    assert res is not None and res.provider == "dify"
    assert captured["task"] == "qa_parse" and captured["query"] == "QUESTION"
    ctx = captured["context"]
    assert "SYSTEM-RULES" in ctx and "QUESTION" in ctx and "last_parsed" in ctx


def test_generate_text_falls_back_to_qwen_when_dify_fails(monkeypatch) -> None:
    """Dify 调用失败时自动降级到通义千问，不抛异常。"""
    gw = LLMGateway()
    monkeypatch.setattr(LLMGateway, "dify_configured", property(lambda self: True))
    monkeypatch.setattr(LLMGateway, "qwen_configured", property(lambda self: True))

    def boom(task: str, query: str, context: str) -> str:
        raise RuntimeError("dify down")

    monkeypatch.setattr(gw, "_call_dify", boom)
    monkeypatch.setattr(gw, "_call_qwen", lambda system, user, json_mode: "qwen-fallback")

    res = gw.generate_text("qa_narrative", "SYS", "USER", context="{}")
    assert res is not None and res.provider == "qwen" and res.text == "qwen-fallback"
    assert "Dify 调用失败" in gw.last_error


def test_extract_json_tolerates_code_fence_and_chatter() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('结果如下：{"a": 2} 请查收') == {"a": 2}
    assert extract_json("无法输出") is None
