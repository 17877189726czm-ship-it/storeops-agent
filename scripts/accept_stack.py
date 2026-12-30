"""一次性 Compose 验收，禁止输出密钥，显式区分本地及 Dify 结果。"""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from datetime import datetime, timezone

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def drill(execute, command, report):
    """Only called inside the random acceptance project, never the default stack."""
    probe = (ROOT/"scripts/recovery_probe.py").read_bytes()
    completed = report["recovery"] = []
    state = {}  # temporary test session stays in memory, never in commands or reports
    for stage, args in [
        ("baseline", []),
        ("mysql_down", ["stop", "-t", "15", "mysql"]),
        ("mysql_restored", ["up", "-d", "--wait", "--wait-timeout", "120", "mysql"]),
        ("redis_down", ["stop", "redis"]),
        ("redis_online", ["up", "-d", "--wait", "--wait-timeout", "60", "redis"]),
        ("app_restored", ["up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "180", "app"]),
    ]:
        report["stage"] = stage
        if args and execute(command + args, timeout=210).returncode:
            return False
        result = execute(command + ["exec", "-T", "app", "python", "-", stage], data=b"previous = " + repr(state).encode() + b"\n" + probe, timeout=100)
        if result.returncode or result.stdout.strip().splitlines()[-1:] != [b"PASS"]:
            return False
        if stage == "baseline":
            state = json.loads(result.stdout.strip().splitlines()[-2])
        completed.append(stage)
    return True


def run(report, rounds=1, *, recovery=False):
    project = "storeops-check-" + secrets.token_hex(6)
    env = {k:v for k,v in os.environ.items() if not k.startswith(("COMPOSE_", "PROBE_"))}
    if recovery:
        for name in ("DIFY_BASE_URL", "DIFY_API_KEY", "DIFY_APP_TYPE", "DASHSCOPE_API_KEY"):
            env.pop(name, None)
        report["dify"] = "not_requested"
    env.update(PROBE_DB_PASSWORD=secrets.token_hex(24), PROBE_CACHE_PASSWORD=secrets.token_hex(24))
    command = ["docker", "compose", "--env-file", ".env.example", "-p", project, "-f", "compose.acceptance.yaml"]
    report["project"] = project

    def execute(cmd, *, data=None, timeout=40):
        return subprocess.run(cmd, cwd=ROOT, env=env, input=data, capture_output=True, timeout=timeout)

    report["stage"] = "compose_config"
    if execute(command + ["config", "--quiet"]).returncode:
        return 1
    report["compose"] = "valid"
    report["stage"] = "docker_engine"
    if execute(["docker", "version", "--format", "{{.Server.Version}}"]).returncode:
        return 1
    report["stage"] = "settings"
    config = {}
    try:
        if not recovery and (ROOT/".env").is_file():
            config = dotenv_values(ROOT/".env", interpolate=False)
    except PermissionError:
        report["config_file"] = "unreadable"

    def setting(name):
        return (os.getenv(name, config.get(name)) or "").strip()

    url, key = ("", "") if recovery else (setting("DIFY_BASE_URL").rstrip("/"), setting("DIFY_API_KEY"))
    if url and key and url.startswith("https://"):
        env.update(PROBE_DIFY_URL=url.removesuffix("/v1"), PROBE_DIFY_KEY=key,
                   PROBE_DIFY_TYPE=setting("DIFY_APP_TYPE") or "auto")
        report["dify"] = "pending"
    elif not recovery:
        report["dify"] = "missing_https_or_key"
    try:
        report["stage"] = "compose_up"
        if execute(command + ["up", "--build", "-d", "--wait", "--wait-timeout", "240"], timeout=1200).returncode:
            return 1
        if recovery and not drill(execute, command, report):
            return 1
        report["stage"] = "http_probe"
        probe = (ROOT/"scripts/stack_probe.py").read_text(encoding="utf-8-sig").encode()
        result = execute(command + ["exec", "-T", "app", "python", "-", str(rounds)], data=probe, timeout=320 + 200*(rounds-1))
        if result.stdout.strip():
            report["checks"] = json.loads(result.stdout.splitlines()[-1])
        if result.returncode or not all(k in report.get("checks", {}) for k in ("manager", "ops")):
            return 1
        report["mysql_redis_http"] = "passed"
        if recovery:
            report["stage"] = "completed"
            return 0
        if "PROBE_DIFY_KEY" not in env:
            report["stage"] = "dify_configuration"
            return 2
        check = report["checks"]["manager"]
        if (check["parse"] != "rule" or check["answer"] != "dify"
                or len(report["checks"].get("samples", [])) != rounds):
            report["stage"] = "dify_fallback"
            return 1
        report.update(stage="completed", dify="passed")
        return 0
    finally:
        # 仅清理随机命名的本轮项目及其匿名卷，不触碰默认 Compose 项目。
        report["cleanup"] = "failed"
        if not execute(command + ["down", "--volumes"], timeout=120).returncode:
            report["cleanup"] = "done"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--recovery", action="store_true", help="隔离容器故障演练，不调用云端")
    args = parser.parse_args()
    report = {"utc":datetime.now(timezone.utc).isoformat(), "dify":"unverified",
              "mysql_redis_http":"unverified"}
    try:
        status = run(report, args.rounds, recovery=args.recovery)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = type(exc).__name__
        status = 1
    if report.get("cleanup") == "failed":
        status = 1
    report["passed"] = status == 0
    content = json.dumps(report, ensure_ascii=False, indent=2)
    target = ROOT/"eval/reports"/("recovery.json" if args.recovery else "stack-acceptance.json")
    target.parent.mkdir(exist_ok=True, parents=True)
    if target.is_file():
        previous = json.loads(target.read_text(encoding="utf8"))
        if previous.get("passed"):
            stamp = "".join(c for c in previous["utc"] if c.isdigit())[:14]
            target.with_name(f"{'recovery' if args.recovery else 'stack'}-passed-{stamp}.json").write_bytes(target.read_bytes())
    target.write_text(content, encoding="utf8")
    print(content)
    return status


if __name__ == "__main__":
    sys.exit(main())
