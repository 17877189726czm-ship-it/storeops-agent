"""故障只注入测试进程，不连接真实数据库、Redis 或 Dify。"""
import json
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, InterfaceError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.cache import cache
from app.config import settings
from app.models import DailyMetric, QaLog
from app.services import qa
from app.services.llm import LLMGateway
from app.services.nlu import parse_with_rules

ASK = "/api/qa/ask"
LOCAL = "/api/workflows/run?local_only=true"
BRIEF = "请结合历史基线解读昨天本店营业额"
GENERAL = "昨天营业额和客单价一起看，表现怎么样"
PRIVATE = "internal-only-98765"


def payload(query, sid=None):
    return dict(query=query, session_id=sid or uuid4().hex, role="manager",
                scope={"type":"store","value":"S0001"})


@pytest.fixture
def amount(db, latest_date):
    value = db.scalar(select(DailyMetric.revenue).filter_by(store_id="S0001",biz_date=latest_date))
    return f"¥{value:,.2f}"


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(settings, "dify_api_key", "offline")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid")
    monkeypatch.setattr(LLMGateway, "_detect_dify_mode", lambda self: "workflow")
    monkeypatch.setattr(qa, "llm_gateway", LLMGateway())
    return monkeypatch


def workflow(url, output):
    return httpx.Response(200,request=httpx.Request("POST",url),
                          json={"data":{"status":"succeeded","outputs":{"text":output}}})


@pytest.mark.parametrize("failure", ["timeout", "connect", 429, 503])
@pytest.mark.parametrize("stream", [False, True])
def test_cloud_failure(client, cloud, amount, db, failure, stream):
    calls = []
    def fail(url):
        calls.append(url)
        if failure == "timeout":
            raise httpx.ReadTimeout(PRIVATE)
        if failure == "connect":
            raise httpx.ConnectError(PRIVATE)
        return httpx.Response(failure, request=httpx.Request("POST",url), text=PRIVATE,
                              headers={"Retry-After":"10"})
    @contextmanager
    def streaming(method,url,**kwargs):
        yield fail(url)
    cloud.setattr(httpx, "post", lambda url, **kw:fail(url))
    cloud.setattr(httpx, "stream", streaming)
    r = client.post(ASK, json=payload(BRIEF if stream else GENERAL),
                    headers={"Accept":"application/x-ndjson"} if stream else {})
    assert r.status_code == 200 and PRIVATE not in r.text
    d = json.loads(r.text.splitlines()[-1])["result"] if stream else r.json()
    assert d["hit"] and d["narrative_mode"] == "rule" and amount in d["answer_md"]
    assert db.get(QaLog,d["log_id"]).narrative_mode == "rule"
    assert len(calls) == 1
    assert "本地" in d["answer_md"]


@pytest.mark.parametrize("path", [ASK, LOCAL, "/api/overview"])
@pytest.mark.parametrize("error", [OperationalError, InterfaceError, PoolTimeout])
def test_db_down(client, monkeypatch, path, error):
    def fail(*args, **kw):
        if error == PoolTimeout:
            raise error(PRIVATE)
        raise error("SELECT "+PRIVATE, {}, RuntimeError(PRIVATE))
    with monkeypatch.context() as patch:
        patch.setattr(Session, "execute", fail)
        r = client.get(path) if path == "/api/overview" else client.post(path,json=payload("昨天营业额"))
        assert r.status_code == 503 and PRIVATE not in r.text and "¥" not in r.text
        assert "暂时" in r.json()["detail"]
        assert client.get("/readyz").status_code == 503
    assert client.get("/readyz").status_code == 204


@pytest.mark.parametrize("path", [ASK,LOCAL])
@pytest.mark.parametrize("stage", ["get","set"])
def test_redis_down(client, monkeypatch, amount, path, stage):
    class Broken:
        def get(self, key):
            if stage == "get":
                raise ConnectionError(PRIVATE)
        def set(self, *args, **kwargs):
            raise TimeoutError(PRIVATE)
    monkeypatch.setattr(cache,"_configured",True)
    monkeypatch.setattr(cache,"_redis",Broken())
    monkeypatch.setattr(cache,"_redis_error","")
    monkeypatch.setattr(cache,"backend","redis")
    sid = uuid4().hex
    r = client.post(path,json=payload("昨天营业额",sid))
    assert r.status_code == 200 and amount in r.json()["answer_md"] and PRIVATE not in r.text
    assert cache.backend == "memory" and client.get("/readyz").status_code == 503
    assert client.post(path,json=payload("S0002营业额",sid)).status_code == 403
    lost = client.post(path,json=payload("客流呢？")).json()
    assert not lost["hit"] and "日期" in lost["answer_md"]


@pytest.mark.parametrize("issue", ["metric","scope","malformed"])
def test_bad_parse(client, cloud, latest_date, issue, amount):
    def post(url, **kw):
        if kw["json"]["inputs"]["task"] == "qa_narrative":
            return workflow(url, "营业额为987654.32元")
        result = parse_with_rules(GENERAL, latest_date)[0]
        result["date_range"].pop("label")
        if issue == "scope":
            result["filters"]["store_ids"] = ["S0002"]
        elif issue == "metric":
            result["metrics"] = ["traffic"]
        return workflow(url, "not-json" if issue == "malformed" else json.dumps(result))
    cloud.setattr(httpx, "post", post)
    data = client.post(ASK,json=payload(GENERAL)).json()
    assert data["mode"] == "rule" and data["parsed"]["metrics"][0] == "revenue"
    assert data["parsed"]["filters"]["store_ids"] == ["S0001"]
    assert data["narrative_mode"] == "rule" and amount in data["answer_md"]


@pytest.mark.parametrize("stream", [True,False])
def test_wrong_amount_never_published(client, cloud, amount, db, stream):
    false = "营业额为987654.32元"
    @contextmanager
    def streaming(method,url,**kw):
        events = [{"event":"text_chunk","data":{"text":v}} for v in ["营业额为98","7654.32元"]]
        events.append({"event":"workflow_finished","data":{"status":"succeeded","outputs":{"text":false}}})
        yield httpx.Response(200,request=httpx.Request(method,url),
                             text="".join("data: "+json.dumps(e)+"\n\n" for e in events))
    cloud.setattr(httpx,"stream",streaming)
    cloud.setattr(httpx,"post",lambda url,**kw:workflow(url,false))
    r = client.post(ASK,json=payload(BRIEF), headers={"Accept":"application/x-ndjson"} if stream else {})
    d = json.loads(r.text.splitlines()[-1])["result"] if stream else r.json()
    assert "营业额为98" not in r.text and "7654.32元" not in r.text
    assert d["narrative_mode"] == "rule" and amount in d["answer_md"]
    assert false not in db.get(QaLog,d["log_id"]).answer


def test_swapped_numbers():
    draft = "订单 **177** 单，客流 **312** 人。"
    assert qa._supported_narrative("客流312人，订单量177单。", draft, False)
    assert not qa._supported_narrative("订单312单，客流177人。", draft, False)
    assert not qa._supported_narrative("营业额九万元。", draft, True)


def test_rate_limit_recovers(client, cloud, amount):
    import time
    calls = []
    def post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return httpx.Response(429, request=httpx.Request("POST",url), headers={"Retry-After":"15"})
        return workflow(url, "建议核对订单。")
    cloud.setattr(httpx, "post", post)
    first = client.post(ASK,json=payload(BRIEF)).json()
    assert first["narrative_mode"] == "rule" and amount in first["answer_md"]
    assert qa.llm_gateway._retry_at > time.monotonic()+10
    second = client.post(ASK,json=payload(BRIEF)).json()
    assert second["narrative_mode"] == "rule" and len(calls) == 1
    qa.llm_gateway._retry_at = time.monotonic()-1
    third = client.post(ASK,json=payload(BRIEF)).json()
    assert third["narrative_mode"] == "dify" and len(calls) == 2


@pytest.mark.parametrize("stream", [False, True])
def test_log_commit_failure(client, cloud, amount, stream):
    def failed_commit(self):
        raise OperationalError("INSERT "+PRIVATE, {}, RuntimeError(PRIVATE))
    def stream_reply(self, system, user):
        yield "建议核对订单。"
        return None
    cloud.setattr(Session, "commit", failed_commit)
    cloud.setattr(LLMGateway, "stream_narrative", stream_reply)
    r = client.post(ASK, json=payload(BRIEF if stream else "昨天营业额"),
                    headers={"Accept":"application/x-ndjson"} if stream else {})
    assert PRIVATE not in r.text
    if stream:
        events = [json.loads(line) for line in r.iter_lines()]
        assert amount in events[0]["preview"] and "error" in events[-1]
        assert not any("result" in event for event in events)
    else:
        assert r.status_code == 503 and "未能确认" in r.json()["detail"]
