"""S0145 模拟验收。复用 15C 临时库，不读取企微配置，不发送外部请求。"""
from datetime import datetime, timedelta
from threading import Event
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import update
from apscheduler.schedulers.background import BackgroundScheduler

from check_dify_15c import check


def verify(web, base, sid, *_):
    from app.database import SessionLocal
    from app.models import StoreNotice
    from app.services import store_notices

    inbox = base+"/notices"
    assert web.get(inbox).json()["mode"] == "simulate"
    assert "qa-notices.js" in web.get("/").text
    decisions = web.get(base+"/decisions").json()
    assert {r["kind"] for r in decisions} == {"经营诊断","排班建议","备货建议"}
    with patch.object(store_notices, "transmit", side_effect=AssertionError("模拟不可发送")) as send:
        for entry in decisions:
            path = f"{base}/{entry['log_id']}/notice"
            preview = web.post(path, json=sid).raise_for_status().json()
            assert preview["mode"] == "simulate" and "S0145" in preview["content"]
            delay = 0 if entry["kind"] == "经营诊断" else 5
            params = dict(sid, mode="simulate", delay=delay)
            item = web.post(path,json=params).raise_for_status().json()
            assert item["content"] == preview["content"]
            assert web.post(path,json=params).json()["duplicate"]
            action = f"{inbox}/{item['id']}/action?action="
            if delay:
                assert item["state"] == "queued"
                if entry["kind"] == "备货建议":
                    assert web.post(action+"cancel").is_success
                with SessionLocal() as db:
                    db.execute(update(StoreNotice).where(StoreNotice.id==item["id"]).values(
                        due=datetime.now()-timedelta(seconds=1)))
                    db.commit()
                # 临时库加速到期，实际在调度线程执行一次。
                done = Event()
                def run():
                    store_notices.tick()
                    done.set()
                worker = BackgroundScheduler()
                worker.add_job(run, "date", run_date=datetime.now()+timedelta(milliseconds=200))
                worker.start()
                try:
                    assert done.wait(5), "通知调度线程未执行完成"
                finally:
                    worker.shutdown()
            else:
                assert item["state"] == "simulated"
                for decision, count in [("decline",2), ("undo",2), ("adopt",3)]:
                    assert web.post(action+decision).raise_for_status().json()["decision"] == decision
                    assert web.get(base+"/insights").json()["total"]["adopt"] == count
        items = web.get(inbox).json()["items"]
        assert sorted(r["state"] for r in items) == ["cancelled","simulated","simulated"]
        assert sum(r["attempts"] for r in items)==2
        send.assert_not_called()
    print("16 S0145 通过：三类预览、立即模拟、定时到期、取消、去重、拒绝/撤销/采纳和统计同步。企微发送调用 0 次。")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请启用断言")
    with TemporaryDirectory() as temp:
        check(Path(temp)/"notice.db",followup=verify)
