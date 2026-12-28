from uuid import uuid4
import secrets

import httpx
import pytest

from app.auth import provision
from app.config import settings


PATH = "/api/workflows/chatflow"


@pytest.fixture
def connected(client, db, monkeypatch):
    # 共用 TestClient 的来源地址相同，各用例独立计数，保留单个用例内的限流。
    from collections import deque
    from app import auth
    monkeypatch.setattr(auth, "_attempts", deque())
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "dify_chatflow_key", "app-dedicated-test")
    monkeypatch.setattr(settings, "dify_chatflow_demo_day", "2026-12-23")
    grants = {}
    monkeypatch.setattr(settings, "dify_chatflow_grants", grants)
    calls = []

    def login(store, grant=True):
        username, password = uuid4().hex, secrets.token_hex(16)
        user = provision(db, username, password, "manager", store)
        if grant:
            grants[user.id] = "store:" + store
        r = client.post("/api/auth/login", json=dict(username=username, password=password))
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    def post(url, **kwargs):
        assert url == "https://api.dify.ai/v1/chat-messages"
        assert kwargs["headers"]["Authorization"] == "Bearer app-dedicated-test"
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        body = kwargs["json"]
        calls.append(body)
        cid = body.get("conversation_id", str(uuid4()))
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"answer": "**区域运营** [1]", "conversation_id": cid})

    monkeypatch.setattr(httpx, "post", post)
    return login, calls


def test_followup_reset_and_scope(client, connected, latest_date):
    login, calls = connected
    a, b = login("S0001"), login("S0002")
    data = dict(query="按营销规范，门店打8.2折需要谁审批？", session_id="shared")
    assert client.get(PATH, headers=a).json()["available"]
    r = client.post(PATH, headers=a, json=data)
    assert r.status_code == 200 and r.json()["answer_md"] == "**区域运营** [1]"
    assert calls[0]["inputs"] == dict(role="manager", scope_type="store", scope_value="S0001",
                                      current_date="2026-12-23", data_end=str(latest_date))
    assert calls[0]["response_mode"] == "blocking" and calls[0]["query"] == data["query"]
    assert "conversation_id" not in calls[0] and "app-dedicated-test" not in r.text
    log = r.json()["log_id"]
    assert client.post(f"/api/qa/logs/{log}/feedback", headers=a, json={"feedback":"up"}).is_success
    assert client.post(f"/api/qa/logs/{log}/feedback", headers=b, json={"feedback":"up"}).status_code == 404
    r = client.post(PATH, headers=a, json=dict(data, query="那8折呢？"))
    assert r.json()["parsed"]["continued"] and calls[1]["conversation_id"] not in r.text
    assert client.post(PATH, headers=b, json=data).is_success
    assert "conversation_id" not in calls[2] and calls[2]["user"] != calls[0]["user"]
    assert client.post("/api/qa/sessions/shared/reset", headers=a).is_success
    assert client.post(PATH, headers=a, json=data).is_success
    assert "conversation_id" not in calls[3]


def test_denied_before_cloud(client, connected, monkeypatch):
    login, calls = connected
    a, b = login("S0001"), login("S0002", grant=False)
    data = {"query": "查本店营业额"}
    assert client.post(PATH, json=data).status_code == 401
    assert client.post(PATH, headers=b, json=data).status_code == 403
    for change, expected in [({"role":"ops"}, 403), ({"query":"查询S0002营业额"}, 403),
                             ({"scope":{"type":"store", "value":"S0002"}}, 403),
                             ({"conversation_id":"fake"}, 422), ({"user":"other"}, 422)]:
        assert client.post(PATH, headers=a, json={**data, **change}).status_code == expected
    monkeypatch.setattr(settings, "dify_chatflow_key", "")
    assert not client.get(PATH, headers=a).json()["available"]
    assert client.post(PATH, headers=a, json=data).status_code == 403
    assert not calls


def test_errors(client, connected, monkeypatch):
    login, calls = connected
    a = login("S0001")
    for code, expected in [(401, 502), (429, 429), (500, 502), (200, 502), (0, 504)]:
        def fail(url, **kwargs):
            calls.append(kwargs)
            if not code:
                raise httpx.ReadTimeout("internal-only")
            return httpx.Response(code, request=httpx.Request("POST", url), text="internal-only")
        monkeypatch.setattr(httpx, "post", fail)
        r = client.post(PATH, headers=a, json={"query":"查询本店营业额"})
        assert r.status_code == expected and "internal-only" not in r.text
    assert len(calls) == 5


def test_cloud_errors_are_distinct_and_redacted(client, connected, monkeypatch):
    login, _ = connected
    headers = login("S0001")
    for code, payload, hint in [
        (403, {}, "鉴权失败"), (500, {}, "HTTP 500"),
        (200, {"event":"error"}, "失败节点"),
        (200, {"answer":"  "}, "直接回复节点"),
        (200, {"answer":"ok", "conversation_id":"bad"}, "未通过校验"),
    ]:
        def fail(url, **kwargs):
            return httpx.Response(code, request=httpx.Request("POST", url),
                                  json=dict(payload, message="internal-only"))
        monkeypatch.setattr(httpx, "post", fail)
        r = client.post(PATH, headers=headers, json={"query":"本店排班和备货"})
        assert r.status_code == 502 and hint in r.json()["detail"]
        assert "internal-only" not in r.text


def test_anonymous_mode(client):
    assert client.get(PATH).json() == {"available": False}
    assert client.post(PATH, json={"query":"测试"}).status_code == 403


def test_single_store_followup(client, connected, latest_date, monkeypatch):
    from app.services import chatflow
    login, calls = connected
    headers = login("S0001")
    answer = f"## 📊 门店经营数据查询\n\n**S0001 · {latest_date}**\n- 营业额 **5,682.49 元**\n\n来源：FastAPI · SQLite 演示库"
    cid = str(uuid4())

    def invoke(body):
        calls.append(body)
        return (answer if len(calls) == 1 else "诊断"), cid

    monkeypatch.setattr(chatflow, "invoke", invoke)
    for q in ("本店营业额", "为什么下降？", "为什么下降？"):
        assert client.post(PATH, headers=headers, json=dict(session_id="follow", query=q)).is_success
    assert calls[1]["query"] == f"请诊断本店 S0001 在 {latest_date} 的营业额下降原因"
    assert calls[1]["conversation_id"] == cid and calls[2]["query"] == "为什么下降？"
    assert not chatflow.revenue_day(answer.replace("S0001", "S0002"), calls[0]["inputs"])
    assert not chatflow.revenue_day(answer.replace("营业额", "客单价"), calls[0]["inputs"])


@pytest.mark.parametrize("failure,status,retry", [
    (httpx.ConnectTimeout,504,True), (httpx.PoolTimeout,504,True),
    (httpx.ConnectError,502,True), (httpx.ReadTimeout,504,False),
    (httpx.WriteTimeout,504,False), (httpx.ReadError,502,False),
])
def test_cloud_recovery(client, connected, monkeypatch, failure, status, retry):
    login, calls = connected
    headers = login("S0001")
    monkeypatch.setattr(settings, "dify_timeout", 45)
    assert client.get(PATH,headers=headers).json()["wait_ms"] == 70000
    original = httpx.post
    def fail(url, **kwargs):
        calls.append(kwargs["json"])
        timeout = kwargs["timeout"]
        assert (timeout.connect, timeout.write, timeout.read, timeout.pool) == (5,10,45,5)
        raise failure("internal-only")
    payload = dict(query="查询本店营业额", session_id="retry19")
    client.post(PATH,headers=headers,json=payload).raise_for_status()
    monkeypatch.setattr(httpx,"post",fail)
    response = client.post(PATH,headers=headers,json=payload)
    assert response.status_code == status and "internal-only" not in response.text
    assert (response.headers.get("x-chatflow-recovery") == "retry") == retry
    assert len(calls) == 2
    monkeypatch.setattr(httpx,"post",original)
    client.post(PATH,headers=headers,json=payload).raise_for_status()
    assert len(calls) == 3 and calls[1]["conversation_id"] == calls[2]["conversation_id"]


def test_throttle_and_expired_session(client, connected, monkeypatch):
    login, calls = connected
    headers = login("S0001")
    data = dict(query="本店营业额",session_id="expired19")
    client.post(PATH,headers=headers,json=data).raise_for_status()
    statuses = iter([(429,"25"),(429,"internal-only"),(404,"")])
    def fail(url, **kwargs):
        calls.append(kwargs["json"])
        code, delay = next(statuses)
        return httpx.Response(code,headers={"Retry-After":delay},request=httpx.Request("POST",url))
    monkeypatch.setattr(httpx,"post",fail)
    for status, delay in [(429,"25"),(429,None),(409,None)]:
        r = client.post(PATH,headers=headers,json=data)
        assert r.status_code == status and r.headers.get("retry-after") == delay
        assert "internal-only" not in r.text and "x-chatflow-recovery" not in r.headers
    assert len(calls) == 4
