"""Account and scope contracts on synthetic data only."""
from collections import deque
import secrets

import pytest
from sqlalchemy import select

from app import auth
from app.cache import cache
from app.config import settings
from app.models import DailyMetric, QaLog, Store


@pytest.fixture
def accounts(client, db, monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(auth, "_attempts", deque())
    stores = list(db.scalars(select(Store).order_by(Store.id)))
    home = stores[0]
    away = next(s for s in stores if s.region != home.region)

    def create(role, value, username=None):
        credentials = dict(username=username or secrets.token_hex(10), password=secrets.token_urlsafe(22))
        user = auth.provision(db, **credentials, role=role, value=value, replace=bool(username))
        login = client.post("/api/auth/login", json=credentials)
        assert login.status_code == 200 and login.headers["cache-control"] == "no-store"
        return {"Authorization": "Bearer " + login.json()["access_token"]}, user.username

    return create, home, away


@pytest.mark.parametrize("role", ["manager", "ops"])
def test_scope(client, accounts, role):
    create, home, away = accounts
    scope = home.id if role == "manager" else home.region
    headers, _ = create(role, scope)
    meta = client.get("/api/meta", headers=headers).json()
    assert home.id in {s["id"] for s in meta["stores"]}
    assert all(s["region"] == home.region for s in meta["stores"])
    if role == "manager":
        assert len(meta["stores"]) == 1
    for path in ("overview", "live", "diagnosis/records", "diagnosis/records/export",
                 "schedule/advices", "diagnosis/summary"):
        resp = client.get("/api/" + path, headers=headers, params={"store_id":away.id})
        assert resp.status_code == 403, path
        assert resp.headers["cache-control"] == "no-store"
    for path in ("stores/"+away.id, "admin/monitoring", "workflows/runs", "qa/stats", "sync/status"):
        assert client.get("/api/"+path, headers=headers).status_code == 403
    for path in ("/api/qa/ask", "/api/workflows/run"):
        for payload in ({"query":away.id+"昨天营业额"},
                        {"query":"昨天营业额", "scope":{"type":"store","value":away.id}}):
            resp = client.post(path, headers=headers, json=payload)
            assert resp.status_code == 403 and "¥" not in resp.text
    overview = client.get("/api/overview", headers=headers)
    assert overview.status_code == 200 and "qa_total" not in overview.text
    assert away.id not in overview.text


def test_reports_and_login_privacy(client, accounts):
    create, home, away = accounts
    owner, _ = create("manager", home.id)
    other, _ = create("manager", away.id)
    payload = dict(scope_type="store", scope_value=home.id)
    report = client.post("/api/review/generate", json=payload, headers=owner).json()
    path = "/api/review/reports/" + str(report["id"])
    for suffix in ("", "/export"):
        response = client.get(path+suffix, headers=owner)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert client.get(path+suffix, headers=other).status_code == 404
    assert client.post("/api/review/generate", json=payload, headers=other).status_code == 403
    assert all(item["scope_value"] == away.id for item in
               client.get("/api/review/reports", headers=other).json()["items"])
    invalid = client.post("/api/auth/login", json={"username":"demo", "password":["private-marker"]})
    assert invalid.status_code == 422 and "private-marker" not in invalid.text
    assert client.post("/api/auth/logout", headers=owner).status_code == 200
    assert client.get(path, headers=owner).status_code == 401


def test_config_does_not_print_credentials():
    marker = "private-marker"
    data = settings.model_copy(update=dict(mysql_password=marker, database_url=marker, redis_url=marker,
        dify_api_key=marker, workflow_stage_keys={"summary":marker}, wecom_webhook_url=marker,
        dashscope_api_key=marker, sync_api_key=marker, dify_chatflow_key=marker))
    assert data.mysql_password == marker
    assert marker not in repr(data) + str(data) + data.model_dump_json()


class FakeRedis:
    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex):
        self.data[key] = value

    def incr(self, key):
        self.data[key] = int(self.get(key) or 0) + 1

    def delete(self, key):
        return int(self.data.pop(key, None) is not None)


@pytest.mark.parametrize("backend", ["memory", "redis"])
def test_dialogue_isolation(client, db, accounts, latest_date, monkeypatch, backend):
    if backend == "redis":
        fake = FakeRedis()
        fake.data = {}
        monkeypatch.setattr(cache, "_redis", fake)
        monkeypatch.setattr(cache, "backend", "redis")
    create, home, away = accounts
    first, username = create("manager", home.id)
    peer, _ = create("manager", home.id)
    sid = secrets.token_hex(12)
    def ask(headers, shop):
        resp = client.post("/api/qa/ask", headers=headers, json={
            "query":"昨天本店营业额是多少", "session_id":sid})
        assert resp.status_code == 200
        data = resp.json()
        revenue = db.scalar(select(DailyMetric.revenue).filter_by(store_id=shop.id,biz_date=latest_date))
        assert f"{revenue:.2f}" in data["answer_md"].replace(",", "")
        assert data["session_id"] == sid
        log = db.get(QaLog, data["log_id"])
        key = "qa:session:" + log.session_id
        assert cache.get_json(key)["scope"]["value"] == shop.id
        return key, log.id

    key, log_id = ask(first, home)
    other, _ = ask(peer, home)
    assert key != other
    feedback = f"/api/qa/logs/{log_id}/feedback"
    assert client.post(feedback, headers=peer, json={"feedback":"up"}).status_code == 404
    assert client.post(f"/api/qa/sessions/{sid}/reset", headers=peer).status_code == 200
    assert cache.get_json(key) and not cache.get_json(other)
    transferred, _ = create("manager", away.id, username)
    assert client.get("/api/meta", headers=first).status_code == 401
    assert client.post(feedback, headers=transferred, json={"feedback":"up"}).status_code == 404
    new_key, _ = ask(transferred, away)
    assert new_key != key and cache.backend == backend
    assert cache.get_json(key)["scope"]["value"] == home.id
