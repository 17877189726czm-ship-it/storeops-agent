"""Local-only monitoring acceptance, with isolated traces and simulated upstream."""
import json
import secrets
from collections import deque
from contextlib import contextmanager

import httpx
import pytest

from app import monitoring as mon
from app.auth import provision
from app.config import settings
from app.services.llm import LLMGateway


@pytest.fixture(autouse=True)
def window(monkeypatch):
    monkeypatch.setattr(mon, "_recent", deque(maxlen=1000))


def test_access_and_lookup(client, db, monkeypatch, any_store):
    assert client.get(mon.PATH).status_code == 403
    monkeypatch.setattr(settings, "auth_enabled", True)
    assert client.get(mon.PATH).status_code == 401
    for role, scope in [("manager", any_store["id"]), ("ops", any_store["region"]), ("admin", "")]:
        credentials = dict(username=secrets.token_hex(8), password=secrets.token_urlsafe(20))
        provision(db, **credentials, role=role, value=scope)
        login = client.post("/api/auth/login", json=credentials)
        token = login.json()["access_token"]
        headers = {"Authorization": "Bearer " + token}
        uid = login.headers["x-trace-id"]
        response = client.get(mon.PATH, params={"trace_id": uid}, headers=headers)
        if role != "admin":
            assert response.status_code == 403
            continue
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert [r["id"] for r in response.json()["traces"]] == [uid]
        assert token not in response.text and credentials["username"] not in response.text
        assert client.get(mon.PATH+"?trace_id=bad", headers=headers).status_code == 422
        assert client.get(mon.PATH, headers=headers).json()["requests"]["count"] == 3


@pytest.mark.parametrize("broken", [False, True])
def test_stream(client, monkeypatch, broken):
    monkeypatch.setattr(settings, "dify_api_key", "offline-key")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid")
    monkeypatch.setattr(LLMGateway, "_detect_dify_mode", lambda self: "chat")
    ids = []

    @contextmanager
    def stream(method, url, **kwargs):
        ids.append(kwargs["headers"]["X-Trace-ID"])
        if broken:
            raise httpx.ReadTimeout("secret upstream detail")
        events = [{"event": "message", "answer": "请核对订单。"},
                  {"event": "message_end", "metadata": {"usage": {
                      "total_tokens": 14, "total_price": "0.021", "currency": "USD"}}}]
        body = "".join("data: "+json.dumps(e)+"\n\n" for e in events)
        yield httpx.Response(200, request=httpx.Request(method, url), content=body,
                             headers={"Content-Type": "text/event-stream"})

    monkeypatch.setattr(httpx, "stream", stream)
    query = "请结合历史基线解读昨天本店营业额"
    resp = client.post("/api/qa/ask", headers={"Accept": "application/x-ndjson"},
                       json=dict(query=query, role="manager", scope=dict(type="store", value="S0001")))
    assert ids == [resp.headers["x-trace-id"]]
    data = mon.snapshot()
    assert data["traces"][0]["log_id"] == json.loads(list(resp.iter_lines())[-1])["result"]["log_id"]
    assert data["traces"][0]["timings"]["data_ready_ms"] >= 0
    assert data["models"]["dify"]["success"] == int(not broken)
    assert data["fallback_pct"] == (100 if broken else 0)
    assert data["token_samples"] == int(not broken)
    assert data["usd"] == (None if broken else 0.021)
    assert "secret upstream detail" not in str(data) and query not in str(data)
    assert data["cny"] is None and mon.headers() == {}


def test_unhandled_error_has_trace_id(client, monkeypatch):
    from app.main import app
    from app.auth import guard
    from fastapi.testclient import TestClient

    def unavailable():
        raise RuntimeError("private failure")

    monkeypatch.setitem(app.dependency_overrides, guard, unavailable)
    resp = TestClient(app, raise_server_exceptions=False).get("/api/auth/status")
    assert resp.status_code == 500
    assert resp.headers["x-trace-id"] == mon.snapshot()["alerts"][0]["id"]
    assert "private failure" not in resp.text + str(mon.snapshot())


def test_cache_and_estimates(client, monkeypatch):
    assert mon.snapshot()["fallback_pct"] is None
    monkeypatch.setattr(settings, "qwen_input_cny_per_million", 1)
    monkeypatch.setattr(settings, "qwen_output_cny_per_million", 2)
    def simulate():
        mon.cache_read("redis", True)
        mon.cache_read("redis", False)
        mon.cache_read("memory", False)
        with mon.model_call("qwen", "json"):
            mon.usage(dict(prompt_tokens=50, completion_tokens=25))
        with mon.model_call("dify", "chat"):
            mon.usage(dict(total_price="NaN", currency="CNY"))
        mon.error(RuntimeError("hidden"))
    import app.api.qa as qa
    def fake(*args, **kwargs):
        simulate()
        yield {"preview": "ok"}
        raise ValueError("private")
    # Exercise the actual streaming error path inside an ASGI request.
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.add_middleware(mon.TraceMiddleware)

    @app.get("/api/check")
    def check():
        steps = fake()
        return StreamingResponse(qa._events(next(steps), steps, None))

    assert TestClient(app).get("/api/check").status_code == 200
    data = mon.snapshot()
    assert data["alerts"][0]["error"] == "ValueError" and data["failed"] == 1
    assert data["estimated_cny"] == 0.0001 and data["cny"] is None
    assert data["tokens"] == 75
    assert data["caches"]["redis"]["hit_pct"] == 50
    assert data["caches"]["memory"]["hit_pct"] == 0
