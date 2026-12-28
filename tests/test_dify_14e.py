import json
import runpy
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient


def node(name):
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "dify" / (name + ".py")))["main"]


@pytest.fixture
def gateway(client, db, monkeypatch):
    from app.config import settings
    from app.dify_strict_gateway import app
    from app.models import Store
    shops = db.query(Store).filter_by(region="华东").limit(2).all()
    a,b = [shop.id for shop in shops]
    monkeypatch.setattr(settings, "workflow_tools_key", "test-only")
    monkeypatch.setattr(settings, "workflow_scope", "region:华东")
    monkeypatch.setattr(settings, "workflow_dify_users",
                        {"a":"store:"+a, "b":"store:"+b, "ops":"region:华东"})
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        c.headers.update({"Authorization":"Bearer test-only", "X-Dify-User": "a"})
        yield c,a,b


def test_identity(gateway, latest_date):
    c,a,b = gateway
    payload = dict(region="华东", data_end=str(latest_date), target_date=str(latest_date+timedelta(days=1)))
    def post(shop):
        return c.post("schedule", json=dict(payload, store_id=shop)).status_code
    assert post(a) == 200 and post(b) == 403
    assert c.post("metrics/query", json={"region":"华东"}).status_code == 403
    assert c.post("metrics/rank", json={"store_id":a}).status_code == 403
    c.headers["X-Dify-User"] = "b"
    assert post(a) == 403 and post(b) == 200
    c.headers["X-Dify-User"] = "ops"
    assert post(a) == post(b) == 200
    c.headers["X-Dify-User"] = "other"
    assert post(a) == 403
    del c.headers["X-Dify-User"]
    assert post(a) == 403
    del c.headers["Authorization"]
    assert post(a) == 401


def test_query_followup(gateway, latest_date):
    c,a,b = gateway
    day = str(latest_date)
    p = dict(role="manager",scope_type="store",scope_value=a,store_id=a, region="华东",
             intent="metric_query",tasks=["metric_query"],metrics=["revenue"],dimension="store",
             permission_conflict=False,need_clarification=False,date_start=day,date_end=day)
    raw = json.dumps(p)
    req = node("13B1_query")(raw)["request_body"]
    r = c.post("metrics/query",json=json.loads(req))
    parse = node("13B3_answer")
    result = parse(r.status_code,r.text,req)
    assert result["store_id"] == a
    save = node("13D_memory")
    memory = save(raw,result["status"],a,day,day)["next_memory"]
    resolve = node("12A_resolve")
    assert a in resolve("为什么下降？", memory,"manager","store",a,day,day)["resolved_query"]
    assert a not in resolve("备货呢？",memory,"manager","store",b,day,day)["resolved_query"]
    assert not parse(200,r.text, json.dumps(dict(json.loads(req),store_id=b)))["store_id"]
    assert not save(raw,"error",a,day,day)["next_memory"]
    assert not save(raw,"ok","",day,day)["next_memory"]
    assert not parse(200,r.text,json.dumps(dict(json.loads(req),start_date="2020-01-01")))["store_id"]


def test_retrieval(gateway, monkeypatch):
    from app import dify_strict_gateway as api
    c,_,_ = gateway
    q = '门店"折扣"\n审批'
    body = json.loads(node("10A0_request")(q)["request_body"])
    assert body["query"] == q
    monkeypatch.setattr(api.settings,"workflow_dataset_key","")
    assert c.post("knowledge",json=body).status_code == 503
    monkeypatch.setattr(api.settings,"workflow_dataset_key","test")
    monkeypatch.setattr(api.settings,"workflow_dataset_id","test")
    monkeypatch.setattr(api.settings,"dify_base_url","https://api.dify.ai/v1")
    parse = node("10B_parse_knowledge")
    monkeypatch.setattr(api,"retrieve",lambda query: [])
    assert parse(c.post("knowledge",json=body).text)["status"] == "empty"
    monkeypatch.setattr(api,"retrieve",lambda query: [dict(title="规范",snippet="正文")])
    assert parse(c.post("knowledge",json=body).text)["status"] == "ok"
    def timeout(query):
        raise httpx.ReadTimeout("internal detail")
    monkeypatch.setattr(api,"retrieve",timeout)
    r = c.post("knowledge",json=body)
    assert r.status_code == 502 and "internal detail" not in r.text


def test_knowledge_http_contract(gateway, monkeypatch):
    from app.config import settings
    from scripts.check_strict_live import check_knowledge

    c, _, _ = gateway
    monkeypatch.setattr(settings, "workflow_dataset_key", "dataset-test")
    monkeypatch.setattr(settings, "workflow_dataset_id", "demo-id")
    monkeypatch.setattr(settings, "dify_base_url", "https://api.dify.ai/v1")
    doc, = (Path(__file__).resolve().parents[1] / "dify/knowledge").glob("05_*.md")
    clause = next(line for line in doc.read_text(encoding="utf8").splitlines() if "折扣权限" in line)
    calls = []

    def upstream(url, **kwargs):
        calls.append(url)
        assert url == "https://api.dify.ai/v1/datasets/demo-id/retrieve"
        assert kwargs["headers"]["Authorization"] == "Bearer dataset-test"
        assert kwargs["json"] == {"query": "门店打8.5折需要谁审批？"}
        records = [{"segment": {"id": str(i), "document": {"name": doc.name}, "content": text}}
                   for i, text in enumerate(["关键词：折扣", clause, clause])]
        return httpx.Response(200, request=httpx.Request("POST", url), json={"records": records})

    def status(response, expected):
        assert response.status_code == expected
        assert "dataset-test" not in response.text
        evidence = node("10B_parse_knowledge")(response.text)["evidence"]
        assert evidence.count(clause) == 1 and "关键词" not in evidence
        return response

    monkeypatch.setattr(httpx, "post", upstream)
    check_knowledge(c, status)
    c.headers["X-Dify-User"] = "unmapped"
    assert c.post("knowledge", json={"query": "折扣"}).status_code == 403
    assert len(calls) == 1
