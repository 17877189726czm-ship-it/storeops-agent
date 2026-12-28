from scripts import check_phase19d as suite


def test_each_service_alerts_and_recovers_once():
    result = suite.drill()
    assert result["ok"] and len(result["services"]) == 5


def test_monitor_stale_or_unhealthy():
    state = dict(time=100,rows={name:dict(state="ok",ok=True) for name in suite.mon.SERVICES})
    assert suite.heartbeat(state,110)
    assert not suite.heartbeat(state,99)
    assert not suite.heartbeat(state,191)
    state["rows"]["Web 8017"]["state"] = "recovering"
    assert not suite.heartbeat(state,110)
    del state["rows"]["Web 8017"]
    assert not suite.heartbeat(state,110)


def test_frozen_snapshot_and_missing_probe(monkeypatch,tmp_path):
    import json
    monkeypatch.setattr(suite.mon,"OUT",tmp_path)
    monkeypatch.setattr(suite.time,"sleep",lambda n:None)
    monkeypatch.setattr(suite.time,"time",lambda:100)
    state = dict(time=100,rows={name:dict(state="ok",ok=True,ms=1) for name in suite.mon.SERVICES})
    (tmp_path/"status.json").write_text(json.dumps(state),encoding="utf8")
    monkeypatch.setattr(suite.mon,"probe",lambda:state["rows"])
    assert not suite.observe(14)["ok"]
    del state["rows"]["Web 8017"]
    assert suite.observe(14)["services"]["Web 8017"]["failed"] == 14
