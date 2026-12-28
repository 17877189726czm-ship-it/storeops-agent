"""17B 隔离验收。仅启动一次性 MySQL，Redis 使用随机前缀，禁止读取 .env。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
from statistics import median
import subprocess
import sys
from datetime import date
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import pymysql
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@contextmanager
def temporary_mysql(binary):
    with TemporaryDirectory(prefix="storeops17b_") as tmp:
        root = Path(tmp)
        password = secrets.token_hex(24)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        init = root / "init.sql"
        init.write_text(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}';\n"
                        "CREATE DATABASE bench17b CHARACTER SET utf8mb4;\n", encoding="ascii")
        cmd = [str(binary), "--no-defaults", "--console", "--mysqlx=0",
               "--datadir=" + str(root / "db"), "--secure-file-priv=NULL",
               "--bind-address=127.0.0.1", f"--port={port}", "--innodb-buffer-pool-size=64M"]
        subprocess.run(cmd + ["--initialize-insecure"], cwd=root, check=True, timeout=90)
        proc = subprocess.Popen(cmd + ["--init-file=" + str(init)], cwd=root)
        admin = None
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("临时 MySQL 启动失败")
                try:
                    admin = pymysql.connect(host="127.0.0.1", port=port, user="root",
                                            password=password, database="bench17b", connect_timeout=1)
                    break
                except pymysql.OperationalError:
                    sleep(.25)
            if not admin:
                raise RuntimeError("临时 MySQL 未就绪")
            init.unlink()
            os.environ.update(STOREOPS_SKIP_DOTENV="1", DATABASE_URL="", DB_BACKEND="mysql",
                              MYSQL_HOST="127.0.0.1", MYSQL_PORT=str(port), MYSQL_USER="root",
                              MYSQL_PASSWORD=password, MYSQL_DB="bench17b", AUTH_ENABLED="false",
                              CACHE_NAMESPACE="bench17b_" + secrets.token_hex(10))
            yield admin.get_server_info()
        finally:
            if admin:
                try:
                    with admin.cursor() as cursor:
                        cursor.execute("SHUTDOWN")
                finally:
                    admin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


def run(version):
    from app.cache import cache, Cache
    from app.config import settings
    from app.database import engine, init_db
    from app.models import Store, DailyMetric, DiagnosisRecord
    from app.services.overview import get_overview
    from app.services.diagnosis import get_summary

    if not cache._redis or not engine.url.database == "bench17b":
        raise RuntimeError("必须连接到临时 MySQL 和真实 Redis")
    client = cache._redis
    report = dict(mysql=version, redis=client.info("server")["redis_version"], cases={})
    snapshot = (ROOT / "data/local_workflow.db").as_uri()
    source = create_engine("sqlite:///" + snapshot + "?mode=ro&uri=true")
    try:
        init_db()
        with source.connect() as src, engine.begin() as dst:
            for model in (Store, DailyMetric, DiagnosisRecord):
                table = model.__table__
                rows = src.execute(select(table)).mappings().all()
                report[table.name] = len(rows)
                for i in range(0, len(rows), 1000):
                    dst.execute(table.insert(), [dict(row) for row in rows[i:i+1000]])
        assert report["stores"] == 240 and report["daily_metrics"] == 20160
        queries = []

        @event.listens_for(engine, "before_cursor_execute")
        def count(*_):
            queries.append(1)

        def invalidate():
            for prefix in ("overview:", "diag:"):
                cache.invalidate_prefix(prefix)

        def request(_):
            start = perf_counter()
            with Session(engine) as db:
                data = get_overview(db, **scope)
            return (perf_counter()-start)*1000, data

        # 预建并发连接，避免仅第一组承担连接池启动成本。
        from threading import Barrier
        barrier = Barrier(4)

        def warm_pool(_):
            with engine.connect() as conn:
                barrier.wait(timeout=10)
                conn.exec_driver_sql("SELECT 1")
                client.ping()

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(warm_pool, range(4)))

        for name, scope, size in [("S0145", dict(store_id="S0145"), 1),
                                  ("east", dict(region="华东"), 40), ("all", {}, 240)]:
            invalidate()
            _, expected = request(0)
            assert expected["store_count"] == size and expected["date"] == "2026-12-19"
            with Session(source) as db:
                # 不走共享缓存来计算 SQLite 参照值
                from sqlalchemy import func
                stmt = select(func.sum(DailyMetric.revenue)).join(Store).where(
                    DailyMetric.biz_date == "2026-12-19")
                if "store_id" in scope:
                    stmt = stmt.where(Store.id == scope["store_id"])
                if "region" in scope:
                    stmt = stmt.where(Store.region == scope["region"])
                assert round(db.scalar(stmt), 2) == expected["kpis"][0]["value"]
            result = report["cases"][name] = {}
            for mode in ("cold", "warm", "warm4"):
                queries.clear()
                before = cache.info()
                if mode == "warm4":
                    with ThreadPoolExecutor(4) as pool:
                        samples = list(pool.map(request, range(24)))
                else:
                    samples = []
                    for i in range(24):
                        if mode == "cold":
                            invalidate()
                        samples.append(request(i))
                assert all(data == expected for _, data in samples), name
                times = sorted(t for t, _ in samples)
                hits = cache.info()["hits"] - before["hits"]
                if mode != "cold":
                    assert len(queries) == hits == 24
                result[mode] = dict(n=24, p50_ms=round(median(times), 2),
                                    p95_ms=round(times[22], 2), sql=len(queries)/24, hits=hits)
            assert result["warm"]["p95_ms"] < result["cold"]["p95_ms"]
            print(name, result, flush=True)

        def diag(_):
            with Session(engine) as db:
                return get_summary(db, day, store_id="S0145")

        day = date(2026, 12, 19)
        invalidate()
        before = cache.info()
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(diag, range(32)))
        assert all(x == results[0] for x in results) and cache.info()["misses"]-before["misses"] == 1
        peer = Cache(settings.redis_url)
        key = cache.aggregate_key("diag:", day.isoformat(), None, "S0145")
        assert peer.get_json(key) == results[0]
        peer.invalidate_prefix("diag:")
        assert cache.aggregate_key("diag:", day.isoformat(), None, "S0145") != key
        peer.set_json("expiry", 1, ttl=1)
        assert cache.get_json("expiry") == 1
        sleep(1.1)
        assert cache.get_json("expiry") is None
        assert peer.backend == cache.backend == "redis" and not cache.info()["errors"]
        assert engine.pool.checkedout() == 0
        report.update(diag_requests=32, diag_misses=1, peer_invalidation=True,
                      ttl_expired=True, checked_out=0, redis_errors=0)
        return report
    finally:
        source.dispose()
        engine.dispose()
        keys = list(client.scan_iter(match=cache._prefix + "*"))
        if keys:
            client.delete(*keys)
        client.connection_pool.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysqld", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("请关闭 Python 优化模式以执行验收断言")
    os.environ["REDIS_URL"] = "redis://127.0.0.1:16379/0"
    with temporary_mysql(args.mysqld.resolve()) as version:
        output = run(version)
    if args.output:
        with args.output.open("x", encoding="utf8") as f:
            json.dump(output, f, indent=2)
    print("17B PASS", version, output["redis"])
