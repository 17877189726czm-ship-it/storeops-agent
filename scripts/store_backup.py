"""StoreOps local SQLite and Compose MySQL snapshots. Never restore over a live database."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data/phase20b/local.db"
VAULT = ROOT / "backups/storeops"
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml"]
FILES = {"local": "snapshot.db", "mysql": "snapshot.sql"}
TABLES = ("stores", "daily_metrics", "inventory_items", "qa_logs", "review_reports")


class BackupError(Exception):
    pass


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def sqlite_copy(source, target):
    deadline = time.monotonic() + 180

    def progress(*_):
        if time.monotonic() >= deadline:
            raise BackupError("SQLite 备份超时")

    # Exclusive creation also guards against accidentally replacing an existing database.
    with target.open("xb"):
        pass
    with closing(readonly(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst, pages=256, progress=progress)
        dst.execute("PRAGMA journal_mode=DELETE").fetchone()


def inspect_sqlite(path):
    with closing(readonly(path)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("SQLite 完整性检查失败")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise BackupError("SQLite 外键检查失败")
        return {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES}


def docker(args, *, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=180):
    result = subprocess.run(args, cwd=ROOT, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE,
                            timeout=timeout, check=True)
    return (result.stdout or b"").decode("utf8").strip()


def dump_mysql(path, compose):
    # Read credentials only inside the existing Compose database container.
    command = ('export MYSQL_PWD="$MYSQL_PASSWORD"; exec mysqldump -h 127.0.0.1 -u "$MYSQL_USER" '
               '--single-transaction --quick --skip-lock-tables --no-tablespaces '
               '--set-gtid-purged=OFF --hex-blob --default-character-set=utf8mb4 "$MYSQL_DATABASE"')
    with path.open("xb") as f:
        docker(compose + ["exec", "-T", "mysql", "sh", "-ec", command], stdout=f, timeout=900)
    if not path.stat().st_size:
        raise BackupError("MySQL 导出为空")


def drill_mysql(path):
    name = "storeops-restore-" + secrets.token_hex(10)
    # Disposable database with no network, host mounts, published ports or persistent data.
    docker(["docker", "run", "--pull=never", "-d", "--rm", "--network", "none", "--name", name,
            "--tmpfs", "/var/lib/mysql", "-e", "MYSQL_ALLOW_EMPTY_PASSWORD=yes",
            "-e", "MYSQL_DATABASE=restore_test", "mysql:8.4", "--skip-log-bin"])
    try:
        cmd = ["docker", "exec", name]
        # Wait for the final server, not the entrypoint's temporary initialization server.
        docker(cmd + ["sh", "-ec", 'i=0; while [ "$i" -lt 120 ]; do '
                      'read -r process < /proc/1/comm; '
                      'if [ "$process" = mysqld ] && mysql -uroot restore_test -e "SELECT 1" '
                      '>/dev/null 2>&1; then exit 0; fi; i=$((i+1)); sleep 1; done; '
                      'echo "restore timed out" >&2; exit 1'])
        mysql = cmd + ["mysql", "--binary-mode", "-uroot", "-N", "-B", "restore_test"]
        with path.open("rb") as f:
            docker(["docker", "exec", "-i", name, *mysql[len(cmd):]], stdin=f, stdout=subprocess.DEVNULL, timeout=900)
        docker(cmd + ["mysqlcheck", "-uroot", "--check", "restore_test"], timeout=600)
        sql = " UNION ALL ".join(f"SELECT COUNT(*) FROM {t}" for t in TABLES)
        rows = docker(mysql + ["-e", sql]).splitlines()
        return dict(zip(TABLES, map(int, rows), strict=True))
    finally:
        docker(["docker", "rm", "-f", name])


def drill(path, kind):
    if kind == "mysql":
        return drill_mysql(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        recovered = Path(tmp) / "drill.db"
        sqlite_copy(path, recovered)
        counts = inspect_sqlite(recovered)
        if counts != inspect_sqlite(path):
            raise BackupError("恢复后业务表数量不一致")
        return counts


def create(kind, *, source=LOCAL, vault=VAULT, automatic=False, compose=COMPOSE):
    folder = vault / kind
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    tag = now.strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4)
    staging = folder / (".pending-" + tag)
    staging.mkdir(mode=0o700)
    try:
        write_snapshot(kind, source, automatic, now, staging, compose)
        staging.rename(folder / tag)
    except BaseException:
        # Only remove our incomplete files. Never prune published snapshots.
        for filename in (FILES[kind], "manifest.json"):
            (staging / filename).unlink(missing_ok=True)
        staging.rmdir()
        raise
    return folder / tag


def write_snapshot(kind, source, automatic, now, staging, compose):
    path = staging / FILES[kind]
    if kind == "local":
        sqlite_copy(source, path)
    else:
        dump_mysql(path, compose)
    counts = drill(path, kind)
    meta = dict(backend=kind, created=now.isoformat(), automatic=automatic,
                sha256=digest(path), bytes=path.stat().st_size, counts=counts)
    (staging / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf8")


def latest(kind, vault=VAULT):
    folders = [p for p in (vault/kind).glob("20*") if p.is_dir() and (p/"manifest.json").is_file()]
    return max(folders, default=None, key=lambda p: (p/"manifest.json").stat().st_mtime_ns)


def verify(folder, kind, *, restore_to=None):
    meta = json.loads((folder/"manifest.json").read_text(encoding="utf8"))
    path = folder / FILES[kind]
    if meta["backend"] != kind or digest(path) != meta["sha256"]:
        raise BackupError("备份文件校验失败")
    if restore_to is None:
        counts = drill(path, kind)
    else:
        if kind != "local":
            raise BackupError("仅本地模式可恢复到新文件")
        with tempfile.TemporaryDirectory(dir=restore_to.parent) as tmp:
            copy = Path(tmp) / "restored.db"
            sqlite_copy(path, copy)
            counts = inspect_sqlite(copy)
            if counts != meta["counts"]:
                raise BackupError("恢复后业务表数量不一致")
            # Publish without replacing a database, even if created concurrently.
            os.link(copy, restore_to)
    if counts != meta["counts"]:
        raise BackupError("恢复后业务表数量不一致")
    return counts


def daily(kind, *, source=LOCAL, vault=VAULT):
    recent = latest(kind, vault)
    if recent:
        try:
            meta = json.loads((recent/"manifest.json").read_text(encoding="utf8"))
            age = datetime.now(timezone.utc) - datetime.fromisoformat(meta["created"])
            if (meta["backend"] == kind and 0 <= age.total_seconds() < 86400
                    and digest(recent/FILES[kind]) == meta["sha256"]):
                return None
        except (ValueError, TypeError, KeyError, FileNotFoundError):
            # A missing or malformed manifest must not prevent future backups.
            print("最近备份记录不完整，保留原文件并新建备份。", file=sys.stderr)
    return create(kind, source=source, vault=vault, automatic=True)


def watch(kind):
    while True:
        try:
            saved = daily(kind)
            if saved:
                print("自动备份与校验完成", saved, flush=True)
        except Exception as exc:
            print("自动备份失败，一小时后重试", type(exc).__name__, file=sys.stderr, flush=True)
        time.sleep(3600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "verify", "restore-copy", "daily", "status", "watch"])
    parser.add_argument("--mysql", action="store_true", help="Docker Compose MySQL")
    parser.add_argument("--snapshot", help="备份目录名，默认最新一份")
    args = parser.parse_args()
    kind = "mysql" if args.mysql else "local"
    if args.snapshot and args.action not in ("verify", "restore-copy"):
        parser.error("--snapshot 仅用于 verify 或 restore-copy")
    if args.action == "restore-copy" and args.mysql:
        parser.error("MySQL 请使用 verify 在隔离容器内恢复")
    try:
        if args.action == "watch":
            watch(kind)
        if args.action in ("backup","daily"):
            folder = create(kind) if args.action == "backup" else daily(kind)
            print("已备份并通过恢复校验" if folder else "24 小时内已有备份", folder or "")
            return 0
        folder = latest(kind)
        if args.snapshot:
            if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}", args.snapshot):
                raise BackupError("备份编号格式错误")
            folder = VAULT/kind/args.snapshot
        if not folder:
            raise BackupError("尚无可用备份")
        if args.action == "status":
            print(folder, (folder/"manifest.json").read_text(encoding="utf8"))
            return 0
        target = None
        if args.action == "restore-copy":
            dest = ROOT / "data/restored"
            dest.mkdir(parents=True, exist_ok=True)
            target = dest / (folder.name + "-" + secrets.token_hex(4) + ".db")
        print("恢复校验通过", verify(folder, kind, restore_to=target), target or folder)
        return 0
    except BackupError as exc:
        print(exc, file=sys.stderr)
    except Exception as exc:
        print("备份或恢复未完成", type(exc).__name__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
