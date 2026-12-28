from datetime import datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

from app.config import settings
from app.models import StoreNotice
from app.services import chatflow, store_notices as notices
from test_chatflow import connected, PATH
from test_chatflow_actions import plans
from test_chatflow_visual import sample


@pytest.fixture
def delivery(client, connected, db, latest_date, monkeypatch):
    login, _ = connected
    headers = login("S0001")
    monkeypatch.setattr(notices, "HOOKS", {})
    monkeypatch.setattr(settings, "dify_chatflow_demo_day", str(latest_date))
    day = str(latest_date+timedelta(days=1))
    diagnosis, _ = sample(db, latest_date, "diagnosis")
    outputs = iter([diagnosis, *plans(str(latest_date), day), "普通问答"])
    cid = str(uuid4())
    monkeypatch.setattr(chatflow, "invoke", lambda body:(next(outputs), cid))
    sid = dict(session_id="notices")
    def ask():
        r = client.post(PATH, headers=headers, json=dict(sid, query="本店建议")).raise_for_status().json()
        return f"{PATH}/{r['log_id']}/notice"
    return headers, sid, ask


def test_inbox(client, connected, delivery, monkeypatch):
    h, sid, ask = delivery
    second = connected[0]("S0001")
    post = Mock(side_effect=AssertionError("模拟模式禁止联网"))
    monkeypatch.setattr(httpx, "post", post)
    url = PATH+"/notices"
    assert client.get(url).status_code == 401
    for kind in ("经营诊断", "排班建议", "备货建议"):
        path = ask()
        def send(headers=h, **opts):
            return client.post(path,headers=headers,json={**sid,**opts})
        preview = send().json()
        assert kind in preview["content"] and preview["mode"] == "simulate"
        assert send(second).status_code == send(session_id="wrong").status_code == 404
        assert send(mode="live").status_code == 409
        assert send(mode="simulate", content="替换消息").status_code == 422
        row = send(mode="simulate").raise_for_status().json()
        assert row["state"]=="simulated" and row["attempts"]==1
        assert send(mode="simulate").json()["duplicate"]
        action = f"{url}/{row['id']}/action?action="
        assert client.post(action+"adopt", headers=second).status_code==404
        for choice in ("decline","undo","adopt","adopt"):
            assert client.post(action+choice,headers=h).json()["decision"]==choice
        assert client.get(url,headers=h).json()["items"][0]["decision"]=="已采纳"
    assert len(client.get(url,headers=h).json()["items"])==3
    assert len(client.get(PATH+"/decisions",headers=h).json())==9
    assert client.get(PATH+"/insights",headers=h).json()["total"]["adopt"]==3
    assert not client.get(url,headers=second).json()["items"]
    assert client.post(ask(),headers=h,json=sid).status_code==404
    post.assert_not_called()


def due(db, notice_id):
    db.execute(update(StoreNotice).where(StoreNotice.id==notice_id).values(due=datetime.now()-timedelta(seconds=1)))
    db.commit()
    notices.tick()
    return db.get(StoreNotice,notice_id,populate_existing=True)


def test_timer(client, delivery, db, monkeypatch):
    h, sid, ask = delivery
    def schedule():
        return client.post(ask(),headers=h,json=dict(sid,mode="simulate",delay=5)).json()["id"]
    first, second, third = schedule(), schedule(), schedule()
    notices.tick()
    assert db.get(StoreNotice,first).state=="queued"
    assert client.post(f"{PATH}/notices/{first}/action?action=cancel",headers=h).is_success
    assert due(db,first).state=="cancelled"
    assert due(db,second).state=="simulated"
    monkeypatch.setattr(settings,"dify_chatflow_grants",{})
    assert due(db,third).state=="cancelled"


def test_retry(client, delivery, db, monkeypatch):
    h,sid,ask = delivery
    monkeypatch.setitem(notices.HOOKS,"S0001","https://example.invalid/secret")
    post = Mock(side_effect=httpx.ConnectTimeout("secret"))
    monkeypatch.setattr(httpx,"post",post)
    def send():
        return client.post(ask(),headers=h,json=dict(sid,mode="live")).raise_for_status().json()
    row = send()
    assert row["state"]=="retry" and "secret" not in str(row)
    assert due(db,row["id"]).state=="retry"
    assert due(db,row["id"]).state=="failed"
    assert post.call_count==3
    post.side_effect=httpx.ReadTimeout("secret")
    row = send()
    assert row["state"]=="unknown" and due(db,row["id"]).attempts==1
    post.side_effect=None
    post.return_value=httpx.Response(200,json={"errcode":0})
    assert send()["state"]=="sent"
    assert post.call_count==5 and post.call_args.kwargs["follow_redirects"] is False


def test_config_and_reply(tmp_path,monkeypatch):
    monkeypatch.setattr(notices, "HOOKS", {})
    config=tmp_path/"config"
    notices.configure(config)
    assert notices.target("S0145")[0]=="simulate"
    config.write_text("WECOM16_ENABLED=1\nWECOM16_S0145=https://example.invalid", encoding="utf8")
    with pytest.raises(RuntimeError):
        notices.configure(config)
    config.write_text("WECOM16_ENABLED=1\nWECOM16_S0145=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=0123456789abcdef", encoding="utf8")
    notices.configure(config)
    assert notices.target("S0145")[0]=="live" and notices.target("S0001")[0]=="simulate"
    monkeypatch.setattr(httpx, "post", Mock(return_value=httpx.Response(200,json={"errcode":123,"errmsg":"secret"})))
    assert notices.transmit("https://example.invalid","test")==("failed","企微错误码 123")
