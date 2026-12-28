"""通过 8017 Web 和 8018 只读网关联调。仅替换 Dify 传输。"""
import json
import runpy
import secrets
from threading import Thread
from time import sleep
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from phase17c_data import ROOT


def verify(gateway, password, uid, redis_client):
    from app.main import app
    from app.services import chatflow
    from app.cache import cache
    from app.database import SessionLocal
    from app.models import Account
    from app.auth import disable
    from start_phase17c import identity

    assert uid != identity()
    import check_strict_live
    from start_dify_ngrok import verify_17c
    verify_17c("http://127.0.0.1:8018")
    config = dict(WORKFLOW_TOOLS_KEY=gateway.headers["Authorization"].split()[1],
                  WORKFLOW_DIFY_USERS=json.dumps({"check17c":"store:S0145"}))
    with patch.object(check_strict_live, "dotenv_values", return_value=config):
        check_strict_live.run(phase17c=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8017, access_log=False))
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            sleep(.1)
        assert server.started
        with httpx.Client(base_url="http://127.0.0.1:8017", trust_env=False, timeout=15) as web:
            assert web.get("/").is_success and web.get("/api/meta").status_code == 401
            login = web.post("/api/auth/login", json=dict(username="check17c", password=password))
            web.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["access_token"]
            meta = web.get("/api/meta").raise_for_status().json()
            assert meta["data_backend"] == "mysql" and meta["cache"]["backend"] == "redis"
            assert [x["id"] for x in meta["stores"]] == ["S0145"]
            before = cache.info()["hits"]
            first = web.get("/api/overview").raise_for_status().json()
            assert first["store_count"] == 1 and web.get("/api/overview").json() == first
            assert cache.info()["hits"] > before
            assert web.get("/api/overview?store_id=S0001").status_code == 403
            print("Web login, S0145, MySQL, Redis hits, scope PASS", flush=True)
            p = dict(store_id="S0145", date="2026-12-17", start_date="2026-12-17", metrics=["revenue"])
            req = dict(store_id="S0145", region="华东", data_end="2026-12-19")
            plan = dict(req, target_date="2026-12-24")
            assert gateway.get("health", headers={"X-Dify-User":"unknown"}).status_code == 403
            assert gateway.post("metrics/query",json=dict(p,store_id="S0001")).status_code == 403
            answers = []
            for node, path, body in [
                    ("13B3","metrics/query",p), ("13D3","diagnosis",p),
                    ("13E3","schedule",plan), ("13F3","inventory",dict(plan,mode="plan")),
                    ("13F3","inventory",dict(req,mode="stock")),
                    ("13G3","review",dict(req,period="daily",start_date=p["date"],end_date=p["date"]))]:
                res = gateway.post(path,json=body).raise_for_status()
                fn = runpy.run_path(str(ROOT / "dify" / (node + "_answer.py")))["main"]
                out = fn(200,res.text,json.dumps(body))
                assert out["status"] == "ok", (node, out["status"])
                answers.append(out["answer"])
                print(path, "PASS", flush=True)
            assert "5,682.49" in answers[0]
            # 补上 13B4 直接回复节点的固定标题。
            answers[0] = "## 📊 门店经营数据查询\n\n" + answers[0]
            multi = gateway.post("multi_task", json=dict(plan, current_date="2026-12-23",
                                 tasks=["schedule","inventory"])).raise_for_status().json()["data"]
            assert not multi["errors"] and set(multi["steps"]) == {"schedule", "inventory"}
            cid = str(uuid4())
            calls = []
            def mock(body):
                assert body["inputs"]["scope_value"] == "S0145"
                if calls:
                    assert body["conversation_id"] == cid
                calls.append(body)
                return answers.pop(0), cid
            base = "/api/workflows/chatflow"
            prior = web.get(base+"/insights?days=7").raise_for_status().json()["total"]["replies"]
            assert web.get(base+"/notices").raise_for_status().json()["mode"] == "simulate"
            sid = secrets.token_hex(8)
            with patch.object(chatflow, "invoke", mock):
                for i,q in enumerate(["查询S0145在2026年12月17日的营业额","为什么下降？","排班呢？",
                                      "备货呢？","查看库存","经营复盘"]):
                    result = web.post(base,json=dict(query=q,session_id=sid)).raise_for_status().json()
                    assert "SQLite 演示库" not in result["answer_md"]
                    if i == 0:
                        assert result["visual"]["store"] == "S0145"
                    if i == 1:
                        assert "2026-12-17" in calls[-1]["query"]
                    if i in (1,2,3):
                        assert result["advice"]
                        path = f"{base}/{result['log_id']}"
                        web.post(path+"/decision", json=dict(session_id=sid, decision="adopt")).raise_for_status()
                        if i == 1:
                            payload = dict(session_id=sid, mode="simulate", delay=0)
                            notice = web.post(path+"/notice", json=payload).raise_for_status().json()
                            assert notice["state"] == "simulated"
                            assert web.post(path+"/notice", json=payload).json()["duplicate"]
                assert not answers
                assert web.post(base,json={"query":"查询S0001营业额"}).status_code == 403
            assert any(redis_client.scan_iter(match="phase17c:*:chatflow:*"))
            assert web.get(base+"/insights?days=7").raise_for_status().json()["total"]["replies"] == prior + 6
            print("Historical replies retained:", prior, " + 6, adoption and simulated notice PASS")
            local = web.post("/api/qa/ask", json={"query":"查询S0145在2026年12月17日的营业额"})
            assert local.raise_for_status().json()["hit"]
            assert cache.backend == "redis" and not cache.info()["errors"]
            from redis.exceptions import ConnectionError, TimeoutError
            try:
                redis_client.execute_command("SHUTDOWN", "NOSAVE")
            except (ConnectionError, TimeoutError):
                pass
            assert web.get("/api/overview").raise_for_status().json()["kpis"] == first["kpis"]
            assert cache.backend == "memory" and cache.info()["errors"]
            assert web.get("/api/overview?store_id=S0001").status_code == 403
            assert web.post("/api/auth/logout").is_success
            assert web.get("/api/meta").status_code == 401
            print("17C PASS: real HTTP + MySQL + Redis, simulated Dify", flush=True)
    finally:
        server.should_exit = True
        thread.join(10)
        with SessionLocal() as db:
            disable(db, db.get(Account, uid))
