"""API 冒烟测试：通过 TestClient 走完前端用到的全部接口。"""
from __future__ import annotations

from datetime import timedelta


def test_health_redacts_database_failure(client, monkeypatch):
    def unavailable(db):
        raise RuntimeError("internal-database-detail")

    monkeypatch.setattr("app.api.system.get_latest_date", unavailable)
    response = client.get("/api/health")
    assert response.json()["status"] == "degraded"
    assert "internal-database-detail" not in response.text


def test_index_and_health(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "门店经营智能体" in r.text
    assert "/static/js/core.js" in r.text
    assert client.get("/static/js/core.js").status_code == 200
    assert client.get("/static/vendor/echarts.min.js").status_code == 200

    health = client.get("/api/health").json()
    assert health["status"] in ("ok", "degraded")
    assert health["data_backend"] == "sqlite"


def test_meta_overview_and_stores(client, latest_date):
    meta = client.get("/api/meta").json()
    assert meta["store_count"] == 24
    assert meta["data_backend"] == "sqlite"
    assert meta["data_end"] == latest_date.isoformat()
    assert len(meta["regions"]) >= 1
    assert meta["llm"]["mode"] == "rule"
    assert meta["wecom"]["mode"] == "simulate"

    ov = client.get("/api/overview").json()
    assert ov["store_count"] == 24
    assert len(ov["kpis"]) >= 6
    assert len(ov["trend"]) >= 7
    assert "ops" in ov

    region = meta["regions"][0]["name"]
    ov_region = client.get("/api/overview", params={"region": region}).json()
    assert region in ov_region["scope_label"]
    assert 0 < ov_region["store_count"] < 24

    store_id = meta["stores"][0]["id"]
    ov_store = client.get("/api/overview", params={"store_id": store_id}).json()
    assert ov_store["store_count"] == 1

    stores = client.get("/api/stores").json()
    assert stores["total"] == 24
    detail = client.get(f"/api/stores/{store_id}")
    assert detail.status_code == 200


def test_qa_endpoints(client):
    r = client.post("/api/qa/ask", json={"query": "昨天营业额下降超过20%的门店有哪些"})
    assert r.status_code == 200
    data = r.json()
    assert data["intent"] == "metric_rank"
    assert data["answer_md"]
    assert data["table"] and data["table"]["rows"]

    # 反馈 + 重置会话
    fb = client.post(f"/api/qa/logs/{data['log_id']}/feedback", json={"feedback": "up"})
    assert fb.status_code == 200
    assert client.post(f"/api/qa/sessions/{data['session_id']}/reset").status_code == 200

    # 店长角色 + 门店范围：服务端强制收窄，越权追问给出提示
    meta = client.get("/api/meta").json()
    store_id = meta["stores"][0]["id"]
    own_region = meta["stores"][0]["region"]
    from app.defaults import REGION_CITIES

    other_region = next(r for r in REGION_CITIES if r != own_region)
    r = client.post(
        "/api/qa/ask",
        json={
            "query": f"{other_region}区昨天营业额最高的是哪几家",
            "role": "manager",
            "scope": {"type": "store", "value": store_id},
        },
    )
    assert r.status_code == 200
    assert "仅可查看本门店" in r.json()["scope_note"]
    assert r.json()["parsed"]["filters"]["store_ids"] == [store_id]

    # 空问题被拒
    assert client.post("/api/qa/ask", json={"query": ""}).status_code == 422
    stats = client.get("/api/qa/stats").json()
    assert stats["total"] >= 2


def test_diagnosis_endpoints(client, latest_date):
    run = client.post("/api/diagnosis/run", json={})
    assert run.status_code == 200
    body = run.json()
    assert body["scanned"] == 24
    assert body["records"] >= 1

    summary = client.get("/api/diagnosis/summary").json()
    assert summary["record_count"] == body["records"]

    records = client.get("/api/diagnosis/records").json()
    assert records["total"] >= 1
    rec = records["items"][0]

    adopt = client.patch(f"/api/diagnosis/records/{rec['id']}", json={"adopted": True})
    assert adopt.status_code == 200 and adopt.json()["adopted"] is True

    push = client.post(f"/api/diagnosis/records/{rec['id']}/push")
    assert push.status_code == 200
    assert push.json()["message"]["status"] in ("已模拟", "已推送")

    rules = client.get("/api/diagnosis/rules").json()
    assert rules["total"] >= 6
    code = rules["items"][0]["code"]
    bad = client.put(f"/api/diagnosis/rules/{code}", json={"condition": {"all": [{"metric": "nope", "op": "<", "value": 1}]}})
    assert bad.status_code == 400
    ok = client.put(f"/api/diagnosis/rules/{code}", json={"enabled": rules["items"][0]["enabled"]})
    assert ok.status_code == 200
    assert client.put("/api/diagnosis/rules/NO_SUCH_RULE", json={"enabled": True}).status_code == 404

    # 日期非法 → 400
    assert client.get("/api/diagnosis/summary", params={"date": "2026/12/14"}).status_code == 400


def test_schedule_endpoints(client, latest_date):
    options = client.get("/api/schedule/options").json()
    store = options["stores"][0]
    window = options["window"]
    assert window["default_date"] == (latest_date + timedelta(days=1)).isoformat()
    assert len(options["stores"]) == 24

    adv = client.post("/api/schedule/advice", json={"store_id": store["id"]})
    assert adv.status_code == 200
    advice = adv.json()
    assert len(advice["shifts"]) == 3
    assert len(advice["purchase"]) >= 5

    push = client.post(f"/api/schedule/advice/{advice['id']}/push")
    assert push.status_code == 200
    assert push.json()["advice"]["pushed"] is False

    history = client.get("/api/schedule/advices", params={"store_id": store["id"]}).json()
    assert history["total"] >= 1
    assert client.get(f"/api/schedule/advice/{advice['id']}").status_code == 200
    assert client.post("/api/schedule/advice", json={"store_id": "NOPE"}).status_code == 404
    assert client.post("/api/schedule/advice", json={}).status_code == 422

    holiday = client.post("/api/schedule/advice", json={"store_id": store["id"], "date": "2027-01-01"}).json()
    assert holiday["holiday_name"] == "元旦"


def test_review_endpoints(client):
    r = client.post("/api/review/generate", json={"scope_type": "group", "period_type": "daily"})
    assert r.status_code == 200
    report = r.json()
    assert report["content_md"] and report["stats"]["store_count"] == 24

    reports = client.get("/api/review/reports").json()
    assert reports["total"] >= 1
    assert client.get(f"/api/review/reports/{report['id']}").status_code == 200
    assert client.get("/api/review/reports/999999").status_code == 404
    assert client.post("/api/review/generate", json={"scope_type": "region", "scope_value": ""}).status_code == 400


def test_knowledge_and_wecom(client):
    docs = client.get("/api/knowledge/docs").json()
    assert docs["total"] >= 8
    doc_id = docs["items"][0]["id"]
    assert client.get(f"/api/knowledge/docs/{doc_id}").status_code == 200

    hits = client.get("/api/knowledge/search", params={"q": "损耗率"}).json()
    assert hits["total"] >= 1
    assert hits["items"][0]["snippet"]

    msgs = client.get("/api/wecom/messages").json()
    assert len(msgs["items"]) >= 1
    assert msgs["items"][0]["status"] in ("已模拟", "已推送")
