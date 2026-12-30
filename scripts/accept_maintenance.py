"""Isolated deployment drill. Never uses the running StoreOps Compose project."""
from datetime import datetime, timezone
import json
import os
import secrets
import re
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from . import store_backup as backup
    from .store_release import Release
else:
    import store_backup as backup
    from store_release import Release


def operation(cmd):
    """Classify failed commands without logging their arguments or environment."""
    if not isinstance(cmd, (list, tuple)):
        return "external_process"
    if "compose" in cmd:
        if "exec" in cmd:
            return "mysql_dump" if "mysql" in cmd else "app_readiness"
        if "up" in cmd:
            return "compose_start" if "--build" in cmd else "switch_app"
        for action in ("build", "ps", "down"):
            if action in cmd:
                return "compose_" + action
    if cmd[1:2] == ["exec"]:
        if "sh" in cmd:
            return "restore_wait"
        if "mysqlcheck" in cmd:
            return "restore_check"
        return "restore_counts" if "-e" in cmd else "restore_import"
    if "image" in cmd:
        return "image_" + cmd[2] if cmd[2] in ("tag", "inspect", "rm") else "image"
    return {"run":"restore_start", "rm":"restore_remove", "version":"engine",
            "inspect":"container_inspect"}.get(cmd[1], "other")


def diagnostic(exc):
    result = {"error":type(exc).__name__}
    if not isinstance(exc, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
        return result
    result["operation"] = operation(exc.cmd)
    result["exit_code"] = getattr(exc, "returncode", None)
    raw = exc.stderr or b""
    if isinstance(raw, bytes):
        raw = raw.decode("utf8", errors="replace")
    code = re.search(r"(?i)(?:ERROR |Got error: |errno: |Error: )([0-9]{1,5})\b", raw)
    if code:
        result["server_code"] = int(code[1])
    for fragment, reason in (
        ("access denied", "access_denied"), ("permission denied", "permission_denied"),
        ("no space left", "disk_full"), ("out of memory", "out_of_memory"),
        ("no such container", "missing_container"), ("no such image", "missing_image"),
        ("not running", "container_stopped"), ("unhealthy", "unhealthy"),
        ("not found", "not_found"), ("unknown option", "unknown_option"),
        ("timed out", "timeout"), ("connection refused", "connection_refused"),
        ("doesn't exist", "missing_object"), ("duplicate entry", "duplicate_entry"),
        ("no such file", "missing_file"), ("failed to solve", "build_failed"),
        ("unknown variable", "unknown_variable"), ("cannot connect", "connection_failed"),
    ):
        if fragment in raw.lower():
            result["reason"] = reason
            break
    return result


def cleanup(report, base, tags):
    report["cleanup"] = "failed"
    try:
        backup.docker(base + ["down", "--volumes"], timeout=150)
        report["cleanup"] = "done"
    except Exception as exc:
        report["cleanup_error"] = diagnostic(exc)
        return
    for tag in tags:
        try:
            backup.docker(["docker", "image", "rm", tag])
        except Exception as exc:
            report.setdefault("image_cleanup_errors", []).append(diagnostic(exc))


def run(report):
    project = "storeops-maint-" + secrets.token_hex(6)
    report.update(project=project, stage="docker_engine")
    backup.docker(["docker", "version", "--format", "{{.Server.Version}}"])
    for key in list(os.environ):
        if key.startswith(("PROBE_", "COMPOSE_")):
            del os.environ[key]
    os.environ.update(PROBE_DB_PASSWORD=secrets.token_hex(24), PROBE_CACHE_PASSWORD=secrets.token_hex(24))
    base = ["docker", "compose", "--env-file", ".env.example", "-p", project, "-f", "compose.acceptance.yaml"]
    with tempfile.TemporaryDirectory(prefix="storeops-drill-") as tmp:
        folder = Path(tmp)
        override = folder / "candidate.json"
        override.write_text(json.dumps({"services":{"app":{"build":{"labels":{"storeops.drill":project}}}}}),
                            encoding="utf8")
        release = Release(base + ["-f", str(override)], folder, folder/"backups")
        built = False
        try:
            report["stage"] = "start"
            backup.docker(base + ["up", "--build", "-d", "--wait", "--wait-timeout", "240"], timeout=1200)
            built = True
            report["stage"] = "baseline_image"
            before = release.current_image()
            report["stage"] = "deploy_and_backup"
            release.deploy()
            if before == release.current_image():
                raise RuntimeError("candidate is unchanged")
            report["stage"] = "restore"
            snapshot = backup.latest("mysql", release.vault)
            counts = backup.verify(snapshot, "mysql")
            if counts["stores"] != 24 or counts["daily_metrics"] != 24*42:
                raise RuntimeError("unexpected demo data")
            report["restored"] = counts
            report["stage"] = "rollback"
            release.rollback()
            if before != release.current_image():
                raise RuntimeError("rollback mismatch")
            report["rollback"] = "passed"
            report["stage"] = "completed"
        finally:
            tags = release.tags + ([project+"-app"] if built else [])
            cleanup(report, base, tags)


def main():
    report = dict(utc=datetime.now(timezone.utc).isoformat(), passed=False)
    try:
        run(report)
        report["passed"] = report.get("cleanup") == "done" and not report.get("image_cleanup_errors")
    except (Exception, KeyboardInterrupt) as exc:
        report.update(diagnostic(exc))
        cause = exc.__context__
        if isinstance(cause, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
            report["initial_failure"] = diagnostic(cause)
    path = backup.ROOT/"eval/reports/maintenance.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(report, indent=2)
    path.write_text(content, encoding="utf8")
    print(content)
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
