"""Temporary files and fake Docker only. No operations against installed services."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import store_backup as backup, store_release as release, storeops


@pytest.fixture
def dbfile(tmp_path):
    source = tmp_path/"local.db"
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for table in backup.TABLES:
            db.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY)")
        db.commit()
        yield source, db


def test_live_backup_and_restore_copy(tmp_path, dbfile):
    source, db = dbfile
    db.execute("INSERT INTO stores VALUES(1)")
    db.commit()
    db.execute("INSERT INTO stores VALUES(2)")
    vault = tmp_path/"backups"
    folder = backup.daily("local", source=source, vault=vault)
    assert backup.daily("local", source=source, vault=vault) is None
    assert backup.latest("local",vault) == folder
    assert backup.verify(folder, "local")["stores"] == 1
    db.commit()
    recovered = tmp_path/"recovered.db"
    backup.verify(folder, "local", restore_to=recovered)
    assert backup.inspect_sqlite(recovered)["stores"] == 1
    assert backup.inspect_sqlite(source)["stores"] == 2
    with pytest.raises(FileExistsError):
        backup.verify(folder, "local", restore_to=source)
    assert backup.inspect_sqlite(source)["stores"] == 2


def test_checksum_and_staging(tmp_path, dbfile):
    source, _ = dbfile
    vault = tmp_path/"backups"
    folder = backup.create("local", source=source, vault=vault)
    with (folder/"snapshot.db").open("ab") as f:
        f.write(b"changed")
    with pytest.raises(backup.BackupError):
        backup.verify(folder,"local",restore_to=tmp_path/"unsafe.db")
    assert not (tmp_path/"unsafe.db").exists()
    new = backup.daily("local", source=source, vault=vault)
    assert new != folder and folder.exists()
    with pytest.raises(sqlite3.Error):
        backup.create("local", source=tmp_path/"absent.db", vault=vault)
    assert not list((vault/"local").glob(".pending-*"))
    assert backup.latest("local",vault) == new


def test_restart_stops_only_original(tmp_path,monkeypatch):
    tag = "local-"+"a"*32
    monkeypatch.setattr(storeops, "active", lambda folder: tag)
    steps = []
    monkeypatch.setattr(backup,"create",lambda *a, **kw: steps.append("backup"))
    monkeypatch.setattr(storeops,"stop_current",lambda folder,expected: steps.append(expected))
    monkeypatch.setattr(storeops,"launch",lambda mode,path: steps.append(mode))
    storeops.restart(tmp_path)
    assert steps == ["backup",tag,"local"]


def test_failed_backup_keeps_service_running(tmp_path,monkeypatch):
    monkeypatch.setattr(storeops, "active", lambda folder:"local-"+"b"*32)
    monkeypatch.setattr(backup,"create",Mock(side_effect=OSError()))
    monkeypatch.setattr(storeops,"stop_current",lambda *a,**kw:pytest.fail("stopped"))
    with pytest.raises(OSError):
        storeops.restart(tmp_path)


def test_session_change_is_not_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(storeops, "active", lambda folder: "cloud-"+"a"*32)
    with pytest.raises(storeops.LaunchError):
        storeops.stop_current(tmp_path, expected="local-"+"a"*32)
    assert not list(tmp_path.glob("*.stop"))


def test_backup_worker_stops(monkeypatch):
    done = Mock()
    done.is_set.side_effect = [False, True]
    daily = Mock(return_value=None)
    monkeypatch.setattr(backup, "daily", daily)
    storeops.scheduled_backup(SimpleNamespace(started=True), done, "example")
    daily.assert_called_once_with("local", source="example")
    done.wait.assert_called_once_with(3600)


@pytest.mark.parametrize("fail", [False, True])
def test_mysql_temp_restore(tmp_path, monkeypatch, fail):
    path = tmp_path/"sample.sql"
    path.write_bytes(b"fixture")
    calls = []
    def docker(cmd, **kw):
        calls.append(cmd)
        if kw.get("stdin") and fail:
            raise RuntimeError("import failed")
        return "24\n1008\n168\n0\n1" if "-e" in cmd and "mysql" in cmd else ""
    monkeypatch.setattr(backup, "docker", docker)
    if fail:
        with pytest.raises(RuntimeError):
            backup.drill_mysql(path)
    else:
        assert backup.drill_mysql(path)["daily_metrics"] == 1008
    first = calls[0]
    assert first[first.index("--network")+1] == "none"
    name = first[first.index("--name")+1]
    assert name.startswith("storeops-restore-")
    assert calls[-1] == ["docker","rm","-f",name]


@pytest.mark.parametrize("failure", ["backup","unhealthy","none"])
def test_deployment_and_rollback(tmp_path, monkeypatch, failure):
    machine = release.Release(["docker","compose","-p","fixture"],tmp_path,tmp_path)
    old = "sha256:"+"a"*64
    new = "sha256:"+"b"*64
    image = [old]
    changes = []
    def invoke(*cmd, **kw):
        if "ps" in cmd:
            return "a"*64
        if "inspect" in cmd:
            if "image" not in cmd:
                return image[0]
            return old if "previous-" in cmd[-1] else new
        if "up" in cmd:
            assert "--no-deps" in cmd and cmd[-1]=="app"
            tag = json.loads((tmp_path/"image.json").read_text())["services"]["app"]["image"]
            image[0] = old if "previous-" in tag else new
            changes.append(image[0])
        if "exec" in cmd and failure=="unhealthy" and image[0]==new:
            raise RuntimeError("failed health check")
    monkeypatch.setattr(release,"invoke",invoke)
    monkeypatch.setattr(backup,"create",Mock(return_value=tmp_path/"snapshot",
                        side_effect=RuntimeError("backup failed") if failure=="backup" else None))
    if failure=="none":
        machine.deploy()
        assert image[0]==new
        machine.rollback()
    else:
        with pytest.raises(RuntimeError):
            machine.deploy()
    assert changes == ([] if failure=="backup" else [new,old])
    assert image[0] == old


def test_invalid_manifest_does_not_block_future_backup(tmp_path, dbfile):
    source, _ = dbfile
    folder = backup.create("local", source=source, vault=tmp_path)
    (folder/"manifest.json").write_text("{", encoding="utf8")
    next_folder = backup.daily("local", source=source, vault=tmp_path)
    assert next_folder != folder and folder.is_dir()
    assert backup.verify(next_folder, "local")["stores"] == 0


def test_automatic_backup_on_server_start(tmp_path, dbfile, monkeypatch):
    import threading
    from functools import partial

    monkeypatch.setattr(backup, "daily", partial(backup.daily, vault=tmp_path))
    server = SimpleNamespace(started=True, should_exit=False)
    observed = threading.Event()

    def run():
        for _ in range(100):
            if backup.latest("local", tmp_path):
                observed.set()
                break
            observed.wait(0.05)
    server.run = run
    storeops.serve(server, tmp_path/"stop", backup_db=dbfile[0])
    assert observed.is_set() and server.should_exit
    folder = backup.latest("local", tmp_path)
    assert json.loads((folder/"manifest.json").read_text())["automatic"]


@pytest.mark.parametrize("status,healthy", [(204,True),(503,False)])
def test_local_health_checks_readiness(tmp_path, monkeypatch, status, healthy):
    import httpx
    monkeypatch.setattr(storeops, "active", lambda folder:"local-"+"c"*32)
    client = Mock()
    client.get.return_value.status_code = status
    from contextlib import nullcontext
    monkeypatch.setattr(httpx,"Client",lambda **kw:nullcontext(client))
    if healthy:
        assert storeops.status() == 0
    else:
        with pytest.raises(storeops.LaunchError):
            storeops.status()
    assert client.get.call_args_list[0].args[0].endswith("/readyz")


@pytest.mark.parametrize("cmd,op", [
    (["docker","compose","build","app"], "compose_build"),
    (["docker","compose","exec","-T","mysql","sh","-ec","dump"], "mysql_dump"),
    (["docker","exec","-i","temp","mysql"], "restore_import"),
    (["docker","exec","temp","mysqlcheck"], "restore_check"),
    (["docker","exec","temp","mysql","-e","SELECT"], "restore_counts"),
    (["docker","compose","up","--wait","app"], "switch_app"),
])
def test_drill_diagnostic_never_echoes_credentials(cmd, op):
    import subprocess
    from scripts.accept_maintenance import diagnostic
    exc = subprocess.CalledProcessError(1, cmd, stderr=b"ERROR 1045 Access denied: private-marker")
    details = diagnostic(exc)
    assert details["operation"] == op
    assert details["server_code"] == 1045 and details["reason"] == "access_denied"
    assert "private-marker" not in str(details)


def test_cleanup_failure_keeps_primary_cause(monkeypatch):
    import subprocess
    from scripts.accept_maintenance import cleanup
    report = {"stage":"restore","error":"BackupError"}
    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd)
    monkeypatch.setattr(backup, "docker", fail)
    cleanup(report, ["docker","compose"], [])
    assert report["error"] == "BackupError"
    assert report["cleanup_error"]["operation"] == "compose_down"
    assert report["cleanup"] == "failed"
