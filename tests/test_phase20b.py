"""20B 只用临时目录、临时回环端口和替身，不访问云端或当前服务。"""
import socket
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from scripts import storeops as ops


def test_lock_and_stale_session(tmp_path):
    tag = "cloud-" + "a"*32
    (tmp_path/"session").write_text(tag)
    ops.stop_current(tmp_path)
    assert not (tmp_path/(tag+".stop")).exists()
    with ops.session(tmp_path, "local") as stop:
        assert ops.active(tmp_path) == stop.stem
        with pytest.raises(ops.LaunchError):
            with ops.session(tmp_path, "cloud"):
                pytest.fail("duplicate instance")
        assert not stop.exists()
    assert ops.active(tmp_path) is None


def test_failure_releases_lease(tmp_path):
    with pytest.raises(ValueError):
        with ops.session(tmp_path, "cloud") as signal:
            signal.touch()
            raise ValueError()
    assert not signal.exists() and not (tmp_path/"session").exists()
    with ops.session(tmp_path, "local") as new:
        assert new != signal and not new.exists()


def test_port_conflict_preserves_listener():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen()
        with pytest.raises(ops.LaunchError):
            ops.free([listener.getsockname()[1]])
        with socket.create_connection(listener.getsockname(), timeout=2):
            listener.accept()[0].close()


def test_stop_timeout_cannot_interrupt_next_session(tmp_path):
    with ops.session(tmp_path, "local") as stop:
        with pytest.raises(ops.LaunchError, match="超时"):
            ops.stop_current(tmp_path, timeout=0)
        assert stop.exists()
    with ops.session(tmp_path, "cloud") as new:
        assert new != stop and not new.exists()


def test_failed_tunnel_cleanup(tmp_path, monkeypatch):
    calls = []
    proc = SimpleNamespace(poll=lambda:None, terminate=lambda:calls.append("terminate"),
                           wait=lambda timeout:calls.append("wait"))
    monkeypatch.setattr(ops.subprocess, "Popen", lambda *a, **k: proc)
    def fail(*args):
        raise ops.LaunchError("probe")
    monkeypatch.setattr(ops, "ready_url", fail)
    with pytest.raises(ops.LaunchError, match="probe"):
        with ops.tunnel((["fake"], {}), tmp_path/"stop"):
            pytest.fail("should not start")
    assert calls == ["terminate", "wait"]


def test_watch_can_be_interrupted(tmp_path, monkeypatch):
    event = threading.Event()
    def probe():
        event.set()
        return {name:dict(ms=1,ok=True) for name in ops.mon.SERVICES}
    monkeypatch.setattr(ops.mon,"probe",probe)
    assert ops.mon.watch_locked(tmp_path,"watch",event) == 0
    assert (tmp_path/"status.json").exists()


def test_real_uvicorn_cooperative_stop(tmp_path, monkeypatch):
    async def app(scope, receive, send):
        await send({"type":"http.response.start","status":200,"headers":[]})
        await send({"type":"http.response.body","body":b"ok"})

    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
        monkeypatch.setitem(ops.PORTS,"local",())
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None, access_log=False))
        errors = []
        # 使用真实 Server，保留 started 与 should_exit 状态。
        run_server = server.run
        monkeypatch.setattr(server,"run",lambda:run_server(sockets=[sock]))
        def start():
            try:
                with ops.session(tmp_path, "local") as stop:
                    ops.serve(server,stop)
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=start,daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started or errors:
                    break
                time.sleep(.025)
            assert server.started and not errors
            assert httpx.get(f"http://127.0.0.1:{port}/", trust_env=False).text == "ok"
            ops.stop_current(tmp_path,timeout=8)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
        assert not thread.is_alive() and not errors
        assert ops.active(tmp_path) is None


def test_cloud_stops_on_agent_exit(tmp_path, monkeypatch):
    started = threading.Event()
    stopped = threading.Event()
    def monitor(folder, mode, done):
        started.set()
        if done.wait(5):
            stopped.set()
    monkeypatch.setattr(ops.mon, "watch_locked", monitor)
    server = SimpleNamespace(started=True, should_exit=False)
    def run():
        for _ in range(100):
            if server.should_exit:
                return
            time.sleep(.025)
    server.run = run
    agent = SimpleNamespace(poll=lambda:1 if started.is_set() else None)
    with pytest.raises(ops.LaunchError, match="隧道"):
        ops.serve(server, tmp_path/"stop", agent)
    assert server.should_exit and stopped.is_set()


def test_stop_during_startup(tmp_path):
    stop = tmp_path/"stop"
    stop.touch()
    ops.serve(SimpleNamespace(run=lambda:pytest.fail("should not serve")),stop)


def test_monitor_conflict_preserves_existing_owner(tmp_path,monkeypatch):
    monkeypatch.setattr(ops,"HOME",tmp_path/"home")
    monkeypatch.setattr(ops.mon,"OUT",tmp_path/"monitor")
    monkeypatch.setattr(ops,"preflight",lambda *a:None)
    with ops.mon.exclusive(ops.mon.OUT):
        with pytest.raises(ops.LaunchError, match="19C"):
            ops.launch("cloud",tmp_path/"mysqld")
        assert ops.active(ops.HOME) is None
        with pytest.raises(OSError):
            with ops.mon.exclusive(ops.mon.OUT):
                pytest.fail("lost original lock")
