import json
import secrets
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.auth import provision
from app.cache import Cache, cache
from app.config import settings
from app.database import Base
from app.models import Store
from app.services.llm import LLMGateway
from scripts import accept_stack, stack_probe


def test_compose_private():
    services = yaml.safe_load((Path(__file__).parents[1]/"compose.acceptance.yaml").read_text(encoding="utf8"))["services"]
    for service in services.values():
        assert "ports" not in service and "volumes" not in service and "container_name" not in service
        assert service["healthcheck"]
    env = services["app"]["environment"]
    assert env["AUTH_ENABLED"] == "true" and env["SYNC_ENABLED"] == "false"
    assert env["MYSQL_DB"] == "storeops_acceptance" and env["DB_BACKEND"] == "mysql"


def test_mysql_ddl(client):
    dialect = mysql.dialect()
    assert Base.metadata.tables
    for table in Base.metadata.sorted_tables:
        assert str(CreateTable(table).compile(dialect=dialect))
        for index in table.indexes:
            assert str(CreateIndex(index).compile(dialect=dialect))


def test_unready_cache(client, monkeypatch):
    monkeypatch.setattr(cache, "_configured", True)
    assert client.get("/readyz").status_code == 503
    isolated = Cache("")
    assert isolated.ready()
    isolated._configured = True
    isolated._redis = SimpleNamespace(ping=lambda: True)
    assert isolated.ready()


def test_unready_db(client, monkeypatch):
    from sqlalchemy.orm import Session
    def fail(*args, **kwargs):
        raise RuntimeError("private connection string")
    monkeypatch.setattr(Session, "execute", fail)
    response = client.get("/readyz")
    assert response.status_code == 503 and response.content == b""


@pytest.mark.parametrize("mode", ["local", "simulated_cloud", "final_only", "fallback"])
def test_stack_contract(client, db, latest_date, monkeypatch, mode):
    monkeypatch.setattr(settings, "auth_enabled", True)
    if mode in ("simulated_cloud", "final_only"):
        monkeypatch.setattr(LLMGateway, "dify_configured", property(lambda self: True))
        from app.services.llm import LLMResult
        def stream(self, system, user):
            if mode == "simulated_cloud":
                yield "建议"
                yield "核对订单量。"
            return LLMResult(text="建议核对订单量。", provider="dify")
        monkeypatch.setattr(LLMGateway, "stream_narrative", stream)
    headers = {}
    for role, scope in [("manager","S0001"), ("ops",db.get(Store, "S0001").region)]:
        name, password = secrets.token_hex(6), secrets.token_urlsafe(20)
        provision(db, name, password, role, scope)
        response = client.post("/api/auth/login", json=dict(username=name,password=password))
        headers[role] = {"Authorization":"Bearer "+response.json()["access_token"]}
    if mode == "fallback":
        partial = {}
        with pytest.raises(RuntimeError, match="dify_fallback"):
            stack_probe.verify(client, db, headers, cloud=True, report=partial)
        assert partial["direct"][1]["summary_cache"] == "hit"
        assert partial["manager"]["timings"]["parse_calls"] == 0
        assert partial["manager"]["preview_ms"] is None
    else:
        result = stack_probe.verify(client, db, headers, cloud=mode != "local", rounds=2)
        assert result["performance"]["with_delta"] == (2 if mode == "simulated_cloud" else 0)
        assert len(result["samples"]) == 2


@pytest.mark.parametrize("cloud,code", [(True,0),(False,2)])
def test_runner(monkeypatch, cloud, code):
    monkeypatch.setattr(accept_stack, "dotenv_values", lambda *a, **kw: {})
    monkeypatch.setenv("DIFY_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("DIFY_API_KEY", "mock-secret" if cloud else "")
    calls = []
    def simulate(cmd, **kw):
        calls.append(cmd)
        provider = "dify" if cloud else "rule"
        data = {"manager": {"parse":"rule","answer":provider}, "ops":{}, "samples":[{}]}
        return SimpleNamespace(returncode=0, stdout=json.dumps(data).encode())
    monkeypatch.setattr(accept_stack.subprocess, "run", simulate)
    report = {}
    assert accept_stack.run(report) == code
    assert "mock-secret" not in str((calls,report))
    assert calls[-1][-2:] == ["down","--volumes"]
    assert report["project"].startswith("storeops-check-") and report["project"] in calls[-1]
