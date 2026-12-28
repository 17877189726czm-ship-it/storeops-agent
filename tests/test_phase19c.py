import json

import pytest
from scripts import monitor_phase19c as mon


def sample(ok):
    return {name:dict(ok=ok or name!="网关 8018",ms=3) for name in mon.SERVICES}


def test_transient_and_repeated_failure():
    state = {}
    flags = []
    for i,ok in enumerate([False,True,False,False,False,True,False,True,True,True]):
        state, events = mon.advance(state,sample(ok),1000+i*30)
        flags.append(state["rows"]["网关 8018"]["state"])
    assert flags == ["pending","ok","pending","alert","alert","recovering","alert","recovering","ok","ok"]
    assert [e["kind"] for e in state["events"]] == ["告警","恢复"]


def test_monitor_gap_and_restart():
    state,_ = mon.advance({},sample(False),1000)
    state, events = mon.advance(state,sample(False),1200)
    assert not events
    state, events = mon.advance(state,sample(False),1230)
    assert len(events)==1
    state, events = mon.advance(json.loads(json.dumps(state)),sample(False),1600)
    assert not events and state["rows"]["网关 8018"]["state"]=="alert"
    state,_ = mon.advance(state,sample(True),1630)
    state, events = mon.advance(state,sample(True),1900)
    assert not events and state["rows"]["网关 8018"]["state"]=="recovering"


def test_does_not_log_exception(tmp_path,capsys):
    def fail():
        raise RuntimeError("private-token")
    checks = sample(True)
    checks["Redis 16380"] = mon.measure(fail)
    for i in range(2):
        state = mon.record(tmp_path,{} if not i else state,checks,1000+i*30,"watch")
    assert "private-token" not in capsys.readouterr().out
    for f in tmp_path.iterdir():
        assert "private-token" not in f.read_text(encoding="utf8")
    html = (tmp_path/"index.html").read_text(encoding="utf8")
    assert "监控数据已过期" in html and "Redis 16380" in html and "告警" in html


def test_demo_separate_and_no_requests(tmp_path,monkeypatch):
    monkeypatch.setattr(mon,"probe",lambda:pytest.fail("不应访问实际服务"))
    assert mon.run("demo",tmp_path)==0
    assert not (tmp_path/"status.json").exists()
    state = json.loads((tmp_path/"demo/status.json").read_text(encoding="utf8"))
    assert [e["kind"] for e in state["events"]] == ["告警","恢复"]


def test_single_writer(tmp_path):
    with mon.exclusive(tmp_path):
        with pytest.raises(OSError):
            with mon.exclusive(tmp_path):
                pytest.fail("不允许重复启动")
    with mon.exclusive(tmp_path):
        pass


def test_watch_stops_without_services(tmp_path,monkeypatch):
    checks = iter([False,False,True,True])
    def pause(seconds):
        assert seconds==30
        if len(times)==4:
            raise KeyboardInterrupt
    times = []
    def poll():
        times.append(True)
        return sample(next(checks))
    monkeypatch.setattr(mon,"probe",poll)
    monkeypatch.setattr(mon.time,"sleep",pause)
    with pytest.raises(KeyboardInterrupt):
        mon.run("watch",tmp_path)
    assert len(times)==4
    state = json.loads((tmp_path/"status.json").read_text(encoding="utf8"))
    assert [e["kind"] for e in state["events"]] == ["告警","恢复"]
    monkeypatch.setattr(mon,"probe",lambda:sample(False))
    assert mon.run("once",tmp_path)==1
