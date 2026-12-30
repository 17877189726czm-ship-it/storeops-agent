"""Recovery contracts use only the temporary database and simulated dependencies."""
import json
import secrets
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.auth import provision
from app.cache import cache
from app.config import settings
from app.models import DailyMetric
from app.services import qa
from app.services.llm import LLMGateway
from scripts import accept_stack, recovery_probe


def test_same_session_through_outages(client, db, latest_date, monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", True)
    credentials = dict(username=secrets.token_hex(8), password=secrets.token_urlsafe(21))
    provision(db, **credentials, role="manager", value="S0001")
    login = client.post("/api/auth/login", json=credentials)
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}
    revenue = db.scalar(select(DailyMetric.revenue).filter_by(store_id="S0001", biz_date=latest_date))
    sid = secrets.token_hex(12)

    def check(stage):
        recovery_probe.verify(client, stage, headers, f"{revenue:.2f}", sid)
    check("baseline")
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise OperationalError("private", {}, RuntimeError("connection"))
        patch.setattr(Session, "execute", fail)
        check("mysql_down")
    check("mysql_restored")
    with monkeypatch.context() as patch:
        backend = Mock()
        backend.get.side_effect = ConnectionError("cache unavailable")
        patch.setattr(cache, "_configured", True)
        patch.setattr(cache, "_redis", backend)
        patch.setattr(cache, "backend", "redis")
        patch.setattr(cache, "_redis_error", "")
        check("redis_down")
        assert cache.backend == "memory"
        backend.get.side_effect = None
        backend.get.return_value = '{"stale":true}'
        backend.reset_mock()
        check("redis_online")
        backend.get.assert_not_called()
    check("app_restored")


@pytest.mark.parametrize("failure", ["timeout", 503, 429])
def test_cloud_recovers(client, db, latest_date, monkeypatch, failure):
    gateway = LLMGateway()
    monkeypatch.setattr(qa, "llm_gateway", gateway)
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid")
    monkeypatch.setattr(settings, "dify_api_key", "offline")
    monkeypatch.setattr(gateway, "_detect_dify_mode", lambda: "workflow")
    calls = []
    def respond(url, **kw):
        calls.append(kw["headers"]["X-Trace-ID"])
        req = httpx.Request("POST", url)
        if len(calls) == 1:
            if failure == "timeout":
                raise httpx.ReadTimeout("internal")
            return httpx.Response(failure, request=req, headers={"Retry-After": "10"})
        return httpx.Response(200, request=req, json={"data": {
            "status":"succeeded", "outputs":{"text":"建议核对订单。"}}})
    monkeypatch.setattr(httpx, "post", respond)
    payload = dict(query="请结合历史基线解读昨天本店营业额", role="manager",
                   scope=dict(type="store", value="S0001"), session_id=secrets.token_hex(12))
    def ask():
        return client.post("/api/qa/ask", json=payload).json()
    first = ask()
    assert first["hit"] and first["narrative_mode"] == "rule"
    if failure == 429:
        assert ask()["narrative_mode"] == "rule" and len(calls) == 1
        gateway._retry_at = 0
    final = ask()
    assert final["hit"] and final["narrative_mode"] == "dify"
    revenue = db.scalar(select(DailyMetric.revenue).filter_by(store_id="S0001", biz_date=latest_date))
    for answer in (first, final):
        assert f"{revenue:.2f}" in answer["answer_md"].replace(",", "")
    assert len(set(calls)) == 2


@pytest.mark.parametrize("stop_at", [None, "mysql_down", "redis_down", "app_restored"])
def test_isolated_drill(monkeypatch, stop_at):
    commands = []
    stages = []
    monkeypatch.setenv("DIFY_API_KEY", "never-forward")
    monkeypatch.setenv("DIFY_BASE_URL", "https://example.invalid")
    def execute(cmd, **kwargs):
        commands.append(cmd)
        assert "PROBE_DIFY_KEY" not in kwargs["env"] and "DIFY_API_KEY" not in kwargs["env"]
        result = SimpleNamespace(returncode=0, stdout=b"")
        if "exec" in cmd:
            compile(kwargs["input"], "probe", "exec")
            if cmd[-1] == "1":
                result.stdout = json.dumps({"manager": {}, "ops": {}}).encode()
            else:
                stages.append(cmd[-1])
                if cmd[-1] == "baseline":
                    result.stdout = b'{"token":"test-only","amount":"3.00"}\nPASS'
                else:
                    assert b"test-only" in kwargs["input"]
                    result.stdout = b"PASS" if cmd[-1] != stop_at else b""
        return result
    monkeypatch.setattr(accept_stack.subprocess, "run", execute)
    report = {}
    assert accept_stack.run(report, recovery=True) == int(bool(stop_at))
    assert stages[-1] == (stop_at or "app_restored")
    assert commands[-1][-2:] == ["down", "--volumes"]
    assert all(report["project"] in cmd for cmd in commands if "compose" in cmd)
    assert "test-only" not in str((commands, report))
    assert report["cleanup"] == "done"
