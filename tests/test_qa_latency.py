from unittest.mock import Mock

import pytest

from app.cache import cache
from app.services import qa

SCOPE = {"type":"store", "value":"S0001"}


@pytest.mark.parametrize("query", ["昨天本店营业额是多少", "今日客流", "昨天出了多少单", "前天客单价", "昨儿咱店卖了多少钱"])
def test_direct_never_calls_model(db, query):
    gateway = Mock(active_provider="dify")
    result = qa.ask(db, query=query, role="manager", scope=SCOPE, gateway=gateway)
    gateway.generate_json.assert_not_called()
    gateway.generate_text.assert_not_called()
    assert result["timings"]["parse_calls"] == 0
    if "今日" in query:
        assert not result["hit"] and result["timings"]["summary_cache"] == "bypass"
    else:
        assert result["hit"]


def test_cache_scope_and_refresh(db):
    cache.invalidate_prefix("diag:")
    def ask(store="S0001", query="昨天营业额"):
        return qa.ask(db, query=query, role="manager", scope=dict(SCOPE, value=store))
    first, second = ask(), ask()
    assert first["timings"]["summary_cache"] == "miss"
    assert second["timings"]["summary_cache"] == "hit"
    assert first["answer_md"] == second["answer_md"]
    assert first["log_id"] != second["log_id"] and first["session_id"] != second["session_id"]
    assert ask("S0002")["timings"]["summary_cache"] == "miss"
    assert ask(query="前天营业额")["timings"]["summary_cache"] == "miss"
    cache.invalidate_prefix("diag:")
    assert ask()["timings"]["summary_cache"] == "miss"


def test_preview_precedes_cloud_generation(db):
    model = Mock(active_provider="dify")
    model.generate_json.return_value = None
    model.generate_text.return_value = Mock(provider="dify", text="最终解读")
    events = qa.ask_steps(db, query="请结合历史基线解读昨天本店营业额", scope=SCOPE, gateway=model)
    preview = next(events)["preview"]
    assert "¥" in preview and "基线" in preview
    model.generate_text.assert_not_called()
    result = next(events)
    assert result["answer_md"] == preview + "\n\n最终解读"
    assert result["timings"]["parse_calls"] == 0
    assert result["timings"]["summary_cache"] in {"hit","miss"}
    assert result["timings"]["prompt_chars"] < 220
    model.generate_json.assert_not_called()
    model.generate_text.assert_called_once()


def test_unstructured_interpretation_keeps_model_parser(db, latest_date):
    import json
    model = Mock(active_provider="dify")
    parsed, _ = qa.parse_with_rules("昨天营业额和客单价一起看，表现怎么样", latest_date)
    parsed["date_range"].pop("label")
    model.generate_json.return_value = Mock(provider="dify", text=json.dumps(parsed))
    model.generate_text.return_value = Mock(provider="dify", text="最终解读")
    result = qa.ask(db, query="昨天营业额和客单价一起看，表现怎么样", scope=SCOPE, gateway=model)
    assert result["answer_md"] == "最终解读"
    assert result["timings"]["parse_calls"] == 1
    assert result["timings"]["summary_cache"] == "bypass"
    model.generate_text.assert_called_once()


def test_stream_respects_scope(client):
    resp = client.post("/api/qa/ask", headers={"Accept":"application/x-ndjson"},
        json=dict(role="manager", scope=SCOPE, query="S0002昨天营业额"))
    assert resp.status_code == 403 and "preview" not in resp.text
