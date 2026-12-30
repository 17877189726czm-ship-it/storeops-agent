from concurrent.futures import ThreadPoolExecutor
import secrets
import time

import pytest
from sqlalchemy import select

from app.auth import provision
from app.cache import Cache, cache
from app.config import settings
from app.models import Store, LoginSession, QaLog


@pytest.fixture(scope="module")
def users(client):
    from app.database import SessionLocal
    with SessionLocal() as db:
        first = db.get(Store, "S0001")
        other = db.scalar(select(Store).where(Store.region != first.region))
        accounts = {}
        for name, role, value in [("manager", "manager", first.id), ("ops", "ops", first.region),
                                  ("other", "manager", other.id), ("admin", "admin", "")]:
            password = secrets.token_urlsafe(18)
            user = provision(db, name, password, role, value)
            accounts[name] = (user, password)
        return accounts


def login(client, users, name):
    response = client.post("/api/auth/login", json=dict(username=name, password=users[name][1]))
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


@pytest.fixture
def secured(monkeypatch, users):
    monkeypatch.setattr(settings, "auth_enabled", True)


@pytest.fixture(scope="module")
def tokens(client, users):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "auth_enabled", True)
        return {name: login(client, users, name) for name in users}


def test_login_logout_expiry(client, secured, users, db):
    assert client.get("/api/meta").status_code == 401
    assert client.post("/api/auth/login", json=dict(username="manager", password="wrong")).status_code == 401
    h = login(client, users, "manager")
    assert client.get("/api/auth/me", headers=h).json()["scope"]["value"] == "S0001"
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/meta", headers=h).status_code == 401
    h = login(client, users, "manager")
    import hashlib
    digest = hashlib.sha256(h["Authorization"].split()[1].encode()).hexdigest()
    db.get(LoginSession, digest).expires_at = int(time.time()) - 1
    db.commit()
    assert client.get("/api/meta", headers=h).status_code == 401


@pytest.mark.parametrize("path", ["sync/status", "scheduler/status", "workflows/runs",
                                  "workflows/stats", "wecom/messages", "qa/stats"])
def test_admin_only(client, secured, tokens, path):
    assert client.get("/api/" + path, headers=tokens["ops"]).status_code == 403
    assert client.get("/api/" + path, headers=tokens["admin"]).status_code == 200


def test_filtered_lists(client, secured, users, tokens):
    for name in ("manager", "ops"):
        h = tokens[name]
        stores = client.get("/api/meta", headers=h).json()["stores"]
        assert stores and all(s["region"] == users["ops"][0].scope_value for s in stores)
        if name == "manager":
            assert [s["id"] for s in stores] == ["S0001"]
        assert client.get("/api/stores", headers=h).json()["total"] == len(stores)
        options = client.get("/api/schedule/options", headers=h).json()["stores"]
        assert [s["id"] for s in options] == [s["id"] for s in stores]
        overview = client.get("/api/overview", headers=h).json()
        assert overview["store_count"] == len(stores) and not overview["ops"]
        assert client.get("/api/diagnosis/summary", headers=h).json()["scanned_stores"] == len(stores)


@pytest.mark.parametrize("path", ["overview", "diagnosis/records", "diagnosis/records/export",
                                  "schedule/options", "schedule/advices"])
def test_foreign_store(client, secured, tokens, users, path):
    for name in ("manager", "ops"):
        assert client.get("/api/" + path, params={"store_id": users["other"][0].scope_value},
                          headers=tokens[name]).status_code == 403


@pytest.mark.parametrize("endpoint", ["qa/ask", "workflows/run"])
def test_session_and_feedback(client, secured, tokens, db, endpoint):
    path = "/api/" + endpoint
    payload = dict(query="昨天营业额多少", session_id="shared")
    h = tokens["manager"]
    assert client.post(path, headers=h, json=dict(payload, role="ops")).status_code == 403
    assert client.post(path, headers=h, json=dict(payload, scope={"type":"group"})).status_code == 403
    logs = []
    for name in ("manager", "other"):
        result = client.post(path, headers=tokens[name], json=payload).json()
        assert result["session_id"] == "shared"
        logs.append(db.get(QaLog, result["log_id"]))
    assert logs[0].session_id != logs[1].session_id
    feedback = f"/api/qa/logs/{logs[0].id}/feedback"
    assert client.post(feedback, headers=tokens["other"], json={"feedback":"up"}).status_code == 404
    assert client.post(feedback, headers=h, json={"feedback":"up"}).status_code == 200
    prefix = "workflow:" if endpoint.startswith("workflows") else "qa:session:"
    assert cache.get_json(prefix + logs[0].session_id)
    client.post("/api/qa/sessions/shared/reset", headers=h)
    assert not cache.get_json(prefix + logs[0].session_id)
    assert cache.get_json(prefix + logs[1].session_id)


def test_documents_and_writes(client, secured, tokens, users):
    h, other = tokens["manager"], tokens["other"]
    payload = {"store_id": users["other"][0].scope_value}
    for path in ("diagnosis/run", "schedule/advice"):
        assert client.post("/api/" + path, headers=h, json=payload).status_code == 403
    assert client.post("/api/review/generate", headers=h, json={"scope_type":"group"}).status_code == 403
    review = client.post("/api/review/generate", headers=h, json={"scope_type":"store","scope_value":"S0001"}).json()
    advice = client.post("/api/schedule/advice", headers=h, json={"store_id":"S0001"}).json()
    for path, obj in [("review/reports", review), ("schedule/advice", advice)]:
        for suffix in ("", "/export"):
            url = f"/api/{path}/{obj['id']}{suffix}"
            assert client.get(url, headers=h).status_code == 200
            assert client.get(url, headers=other).status_code in (403,404)
    assert client.post(f"/api/schedule/advice/{advice['id']}/push", headers=h).status_code == 403
    assert all(x["id"] != review["id"] for x in client.get("/api/review/reports", headers=other).json()["items"])


def test_cache_coalesces_and_bounds():
    c = Cache("", capacity=2)
    calls = []
    def load():
        calls.append(True)
        time.sleep(.02)
        return {"n": 1}
    key = c.aggregate_key("overview:", "S0001")
    with ThreadPoolExecutor(12) as pool:
        assert list(pool.map(lambda _: c.remember(key, load, 10), range(36))) == [{"n": 1}] * 36
    assert len(calls) == 1
    c.invalidate_prefix("overview:")
    assert c.aggregate_key("overview:", "S0001") != key
    for i in range(3):
        c.set_json(str(i), i)
    assert c.info()["memory_keys"] == 2 and c.get_json("0") is None
    c.set_json("2", 2, ttl=0)
    assert c.get_json("2") is None


def test_cache_disconnect():
    c = Cache("")
    class Broken:
        def get(self, key):
            raise ConnectionError("private")
    c._redis = Broken()
    assert c.get_json("key") is None
    assert c.info()["redis_error"] == "ConnectionError"
    c.set_json("key", 1)
    assert c.get_json("key") == 1

def test_reset_and_disable_revoke(client, secured, db):
    from app.auth import disable
    name = "temporary"
    password = secrets.token_urlsafe(18)
    user = provision(db, name, password, "manager", "S0001")
    h = login(client, {name: (user, password)}, name)
    new_password = secrets.token_urlsafe(18)
    provision(db, name, new_password, "manager", "S0001", replace=True)
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.post("/api/auth/login", json=dict(username=name, password=password)).status_code == 401
    h = login(client, {name: (user, new_password)}, name)
    disable(db, user)
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.post("/api/auth/login", json=dict(username=name, password=new_password)).status_code == 401


def test_login_limit(client, secured, monkeypatch):
    from app import auth
    from collections import deque
    monkeypatch.setattr(auth, "_attempts", deque())
    for _ in range(30):
        assert client.post("/api/auth/login", json={"username":"manager","password":""}).status_code == 401
    assert client.post("/api/auth/login", json={"username":"manager","password":""}).status_code == 429


def test_scope_and_admin_cache_separation(client, secured, tokens):
    for name in ("admin", "manager", "admin"):
        data = client.get("/api/overview?store_id=S0001", headers=tokens[name]).json()
        assert bool(data["ops"]) == (name == "admin")
    assert client.get("/api/overview?region=*", headers=tokens["ops"]).status_code == 403
    assert client.get("/api/tools/health", headers=tokens["admin"]).status_code == 401


def test_diagnosis_record_scope(client, secured, tokens, db):
    from app.models import DiagnosisRecord
    rec = db.scalar(select(DiagnosisRecord).where(DiagnosisRecord.store_id != "S0001"))
    assert rec
    path = f"/api/diagnosis/records/{rec.id}"
    assert client.patch(path, headers=tokens["manager"], json={"adopted":True}).status_code == 403
    assert client.post(path + "/push", headers=tokens["ops"]).status_code == 403


@pytest.mark.parametrize("endpoint", ["qa/ask", "workflows/run?local_only=true"])
def test_answer_refreshes_only_admin_stats(client, secured, tokens, endpoint, monkeypatch):
    from app.services import overview
    original = overview._build_overview
    builds = []

    def counted(*args):
        builds.append(args[-1])
        return original(*args)

    monkeypatch.setattr(overview, "_build_overview", counted)
    cache.invalidate_prefix("overview:")

    def read(role):
        r = client.get("/api/overview", headers=tokens[role])
        assert r.status_code == 200
        return r.json()

    manager = read("manager")
    region = read("ops")
    baseline = read("admin")["ops"]["qa_total"]
    answer = client.post("/api/" + endpoint, headers=tokens["manager"], json={"query":"昨天营业额"})
    assert answer.json()["hit"]
    assert read("manager") == manager and read("ops") == region
    assert read("admin")["ops"]["qa_total"] == baseline + 1
    assert builds == [True, True, False, False]
    cache.invalidate_prefix("overview:")
    read("manager")
    assert len(builds) == 5


def test_stats_match_log_rows(db):
    from app.services.qa import qa_stats
    db.add_all([QaLog(query="测试", session_id="stats", mode=mode, feedback=feedback, hit=hit, latency_ms=ms)
                for mode, feedback, hit, ms in [("chatflow", "up", True, 13), ("rule", "down", False, 25)]])
    db.flush()
    logs = db.scalars(select(QaLog)).all()
    scored = [r for r in logs if r.mode != "chatflow"]
    result = qa_stats(db)
    assert result["total"] == len(logs) and result["hit_samples"] == len(scored)
    assert result["hits"] == sum(r.hit for r in scored)
    for rating in ("up", "down"):
        assert result[rating] == sum(r.feedback == rating for r in logs)
    assert result["avg_latency_ms"] == round(sum(r.latency_ms for r in logs) / len(logs), 1)
