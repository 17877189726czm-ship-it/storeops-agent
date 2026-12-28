"""临时库验证 15C。模拟云端传输，使用本地计算和 Dify 节点，不操作浏览器。"""
import json
import runpy
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from start_dify_web import ROOT, prepare


def check(target, followup=None):
    password = secrets.token_urlsafe(18)
    prepare("app-offline-15c", password, target)
    from app.main import app
    from app.database import SessionLocal, engine
    from app.dify_metrics_gateway import schedule, inventory, ScheduleRequest, InventoryRequest
    from app.services.tool_executor import Params, execute

    base = "/api/workflows/chatflow"
    scope = dict(type="store", value="S0145")
    req = dict(store_id="S0145", region="华东", data_end="2026-12-19", target_date="2026-12-24")
    cid = str(uuid4())
    answers = []
    sent = []

    def add(node, body, request):
        fn = runpy.run_path(str(ROOT / "dify" / (node + "_answer.py")))["main"]
        result = fn(200, json.dumps(body, default=str), json.dumps(request))
        assert result["status"] == "ok", node
        answers.append(result["answer"])

    def offline(url, **kwargs):
        assert url == "https://api.dify.ai/v1/chat-messages"
        sent.append(kwargs["json"]["query"])
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json=dict(answer=answers.pop(0), conversation_id=cid))

    try:
        with TestClient(app) as web, patch.object(httpx,"post",offline):
            with SessionLocal() as db:
                p = Params(store_id="S0145", date="2026-12-17", start_date="2026-12-17")
                for node, tool in [("13B3","metrics/query"),("13D3","diagnosis")]:
                    add(node,dict(success=True,data=execute(db,tool,p,scope)),p.model_dump(mode="json"))
                add("13E3",schedule(ScheduleRequest(**req),scope,db),req)
                plan = dict(req,mode="plan")
                add("13F3",inventory(InventoryRequest(**plan),scope,db),plan)
                stock = dict(req,mode="stock",target_date=None)
                add("13F3",inventory(InventoryRequest(**stock),scope,db),stock)
            assert "qa-actions.js" in web.get("/").text
            original_answer = answers[0]
            assert "qa-insights.js" in web.get("/").text
            login = web.post("/api/auth/login",json=dict(username="demo15a",password=password))
            web.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["access_token"]
            sid = dict(session_id="offline15c")
            query = "查询S0145在2026年12月17日的营业额"
            for step, keyword in enumerate(["诊断","排班","备货","库存","备货"]):
                reply = web.post(base,json=dict(sid,query=query)).raise_for_status().json()
                query = next(s["query"] for s in reply["suggestions"] if keyword in s["label"])
                assert "S0145" in query
                if step == 0:
                    assert reply["assessable"] is True
                    url = f"{base}/{reply['log_id']}/assessment"
                    assert web.post(url,json=dict(sid,result="hit")).is_success
                if step in (1,2):
                    assert "2026-12-24" in query
                if step == 3:
                    assert "2026-12-19" in query
                if step in (1,2,3):
                    url = f"{base}/{reply['log_id']}/decision"
                    assert web.post(url,json=dict(sid,decision="adopt")).is_success
            assert not answers and len(web.get(base+"/decisions").json()) == 3
            stats = web.get(base+"/insights?days=7").raise_for_status().json()
            assert stats["store"] == "S0145" and stats["total"]["replies"] == 5
            assert stats["total"]["hit"] == 1 and stats["total"]["hit_pct"] == 100
            assert stats["total"]["adopt"] == 3 and all(r["adopt"] == 1 for r in stats["kinds"])
            csv = web.get(base+"/insights.csv?days=7").raise_for_status().content.decode("utf-8-sig")
            assert "S0145,合计,5,0,1,0,100.0,0,0,,3,0,0,100.0," in csv
            report = web.post(base+"/report",json=sid).raise_for_status().text
            assert "问数核对 · 命中" in report
            assert report.count("已采纳") == 3 and "5,682.49" in report and "共 5 条回复" in report
            assert web.post(base+"/report",json=dict(session_id="other")).status_code == 404
            if followup:
                followup(web, base, sid, original_answer, answers, sent)
            print("S0145 离线通过：问数、诊断、排班、备货、库存、三条采纳、会话导出及隔离。")
    finally:
        engine.dispose()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请启用断言")
    with TemporaryDirectory() as tmp:
        check(Path(tmp)/"15c.db")
