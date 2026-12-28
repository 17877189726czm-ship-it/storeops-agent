"""仅测试自行创建的本机临时应用，无外部目标参数。"""
from concurrent.futures import ThreadPoolExecutor
import json
from math import ceil
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
from time import perf_counter, sleep

import httpx
import uvicorn
from sqlalchemy import select

from start_phase5 import prepare


def benchmark(url, accounts):
    from app.cache import cache
    from app.database import SessionLocal
    from app.models import DailyMetric, Store
    from app.services.metrics import get_latest_date

    with SessionLocal() as db:
        latest = get_latest_date(db)
        rows = db.execute(select(Store.id, Store.region, DailyMetric.revenue)
                          .join(DailyMetric, DailyMetric.store_id == Store.id)
                          .where(DailyMetric.biz_date == latest).order_by(Store.id)).all()
    assert len(rows) == 240
    concurrency = 12
    result = dict(stores=len(rows), date=str(latest), concurrency=concurrency,
                  backend=cache.backend, database="SQLite", endpoint="/api/overview", rounds=[])
    with httpx.Client(base_url=url, trust_env=False, timeout=30) as http:
        headers = {}
        for name, password in accounts.items():
            response = http.post("/api/auth/login", json=dict(username=name, password=password))
            response.raise_for_status()
            headers[name] = {"Authorization": "Bearer " + response.json()["access_token"]}

        def read(job):
            name, store_id, expected = job
            start = perf_counter()
            response = http.get("/api/overview", params={"store_id": store_id}, headers=headers[name])
            elapsed = (perf_counter() - start) * 1000
            response.raise_for_status()
            value = response.json()
            assert value["store_count"] == 1 and value["store_id"] == store_id
            assert value["date"] == str(latest)
            assert abs(float(value["kpis"][0]["value"]) - float(expected)) < 0.011
            assert name == "admin" or not value["ops"]
            return elapsed

        jobs = [("manager" if i == 0 else "ops" if region == rows[0][1] else "admin", sid, revenue)
                for i, (sid, region, revenue) in enumerate(rows)]
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            for label, batch in [("cold", jobs), ("warm", jobs), ("same_store_after_invalidation", jobs[:1]*60)]:
                if label != "warm":
                    cache.invalidate_prefix("overview:")
                    cache.invalidate_prefix("diag:")
                before = cache.info()
                start = perf_counter()
                times = sorted(pool.map(read, batch))
                elapsed = perf_counter() - start
                after = cache.info()
                assert after["errors"] == 0
                stats = {f"p{p}_ms": round(times[ceil(len(times)*p/100)-1], 2) for p in (50, 95, 99)}
                result["rounds"].append(dict(name=label, verified=len(times), rps=round(len(times)/elapsed, 2),
                                             cache_hits=after["hits"]-before["hits"],
                                             cache_misses=after["misses"]-before["misses"], **stats))
        for h in headers.values():
            http.post("/api/auth/logout", headers=h).raise_for_status()
    return result


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
        accounts = prepare(Path(directory) / "bench.db", os.getenv("PHASE5_REDIS_URL", ""))
        from app.main import app
        from app.database import engine
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(600):
                if server.started:
                    break
                if not thread.is_alive():
                    raise RuntimeError("服务启动失败")
                sleep(0.1)
            result = benchmark(f"http://127.0.0.1:{sock.getsockname()[1]}", accounts)
            data = json.dumps(result, ensure_ascii=False, indent=2)
            folder = root / "eval" / "reports"
            folder.mkdir(exist_ok=True, parents=True)
            (folder / f"phase5_{result['backend']}.json").write_text(data + "\n", encoding="utf8")
            print(data)
        finally:
            server.should_exit = True
            thread.join(15)
            engine.dispose()


if __name__ == "__main__":
    main()
