"""15C 使用真实节点格式与隔离数据库，禁止联网。"""
import json
import runpy
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from app.config import settings
from app.services import chatflow
from app.services.chatflow_actions import next_steps
from test_chatflow import connected, PATH
from test_chatflow_visual import sample


def node(name, req, data):
    fn = runpy.run_path(str(Path(__file__).parents[1] / "dify" / (name+"_answer.py")))["main"]
    result = fn(200, json.dumps(dict(success=True, data=data)), json.dumps(req))
    assert result["status"] == "ok"
    return result["answer"]


def plans(cutoff, day):
    base = dict(store_id="S0001",target_date=day,data_end=cutoff)
    shifts = [dict(name=n,time="12:00",current=2,suggested=2) for n in ("早班","晚班","高峰支援")]
    schedule = node("13E3",base,dict(store_id="S0001",store_name="样例店",biz_date=day,
        weekday="周四",holiday_name="",shifts=shifts,forecast_orders=120,forecast_traffic=170,max_suggested=4))
    req = dict(base,region="华东",mode="plan")
    plan = node("13F3",req,dict(req,store_name="样例店",forecast_orders=120,
        rows=[dict(ingredient="番茄",unit="斤",stock_qty=1,forecast_usage=6,suggested_purchase=6,risk_label="补货")]))
    return schedule, plan


def test_chain(client, db, connected, latest_date, monkeypatch):
    login, _ = connected
    headers = login("S0001")
    monkeypatch.setattr(settings, "dify_chatflow_demo_day", str(latest_date))
    target = str(latest_date+timedelta(days=1))
    diag, _ = sample(db,latest_date,"diagnosis")
    outputs = iter([diag,*plans(str(latest_date),target)])
    cid = str(uuid4())
    monkeypatch.setattr(chatflow,"invoke",lambda body:(next(outputs),cid))
    sid = dict(session_id="full-chain")
    def ask(q):
        reply = client.post(PATH,headers=headers,json=dict(sid,query=q))
        assert reply.is_success
        return reply.json()
    diagnosis = ask("诊断本店")
    assert diagnosis["advice"]["kind"] == "经营诊断"
    assert target in diagnosis["suggestions"][0]["query"]
    schedule = ask(diagnosis["suggestions"][0]["query"])
    assert schedule["advice"] == dict(kind="排班建议",day=target)
    assert target in schedule["suggestions"][0]["query"]
    plan = ask(schedule["suggestions"][0]["query"])
    assert plan["advice"] == dict(kind="备货建议",day=target)
    assert str(latest_date) in plan["suggestions"][1]["query"]
    log = schedule["log_id"]
    url = f"{PATH}/{log}/decision"
    def choose(d):
        return client.post(url,headers=headers,json=dict(sid,decision=d))
    assert choose("undo").status_code == 409
    for d in ["decline","undo","adopt","adopt"]:
        assert choose(d).json()["decision"] == d
    assert [r["decision"] for r in client.get(PATH+"/decisions",headers=headers).json()] == ["adopt","undo","decline"]
    assert client.post(f"/api/qa/logs/{log}/feedback",headers=headers,json={"feedback":"down"}).is_success
    report = client.post(PATH+"/report",headers=headers,json=sid)
    assert report.is_success and "attachment" in report.headers["content-disposition"]
    assert all(s in report.text for s in ["共 3 条回复","经营指标明细","排班建议** · 已采纳","回答评价 · 不准确","番茄"])
    assert cid not in report.text and "app-dedicated-test" not in report.text


def test_owner_and_session(client, db, connected, latest_date, monkeypatch):
    login,_ = connected
    a,b = login("S0001"),login("S0001")
    answer,_ = sample(db,latest_date,"diagnosis")
    monkeypatch.setattr(chatflow,"invoke",lambda body:(answer,str(uuid4())))
    sid = dict(session_id="isolate")
    log = client.post(PATH,headers=a,json=dict(sid,query="诊断")).json()["log_id"]
    url = f"{PATH}/{log}/decision"
    for h, session in [(b,sid),(a,dict(session_id="other"))]:
        assert client.post(url,headers=h,json=dict(session,decision="adopt")).status_code == 404
        assert client.post(PATH+"/report",headers=h,json=session).status_code == 404
    assert client.post(url,headers=a,json=dict(sid,decision="adopt",store_id="S0002")).status_code == 422
    assert client.post(url,headers=a,json=dict(sid,decision="adopt")).is_success
    assert client.get(PATH+"/decisions",headers=b).json() == []
    assert client.get(PATH+"/decisions").status_code == 401
    monkeypatch.setattr(settings,"dify_chatflow_grants",{})
    assert client.post(PATH+"/report",headers=a,json=sid).status_code == 403


def test_non_actionable(client,connected):
    login,_=connected
    h=login("S0001")
    r=client.post(PATH,headers=h,json=dict(query="审批制度",session_id="none")).json()
    assert r["advice"] is None
    assert client.post(f"{PATH}/{r['log_id']}/decision",headers=h,
                       json=dict(session_id="none",decision="adopt")).status_code == 404


def test_bad_scope_or_target():
    ctx=dict(scope_value="S0001",current_date="2026-12-23",data_end="2026-12-19")
    for text in plans("2026-12-19","2026-12-24"):
        for invalid in [text.replace("S0001","S0002"),text.replace("12-24","12-20"),
                        text.replace("12-19","12-17"),text.replace("12-24","12-32")]:
            extra={}
            assert next_steps(invalid,ctx,extra) is None and not extra
