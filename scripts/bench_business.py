"""隔离的 ASGI 混合压测。仅访问临时应用，默认使用内存缓存。"""
import argparse
import json
import os
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from start_phase5 import prepare


def measure(client, accounts, seconds):
    from app.cache import cache
    from app.database import SessionLocal
    from app.models import DailyMetric, Store, QaLog
    from app.services.metrics import get_latest_date
    from app.services.qa import qa_stats

    with SessionLocal() as db:
        day = get_latest_date(db)
        rows = db.execute(select(Store.id, Store.region, Store.name, DailyMetric.revenue, DailyMetric.traffic)
            .join(DailyMetric, DailyMetric.store_id == Store.id)
            .where(DailyMetric.biz_date == day).order_by(Store.id)).all()
        shop = rows[0]
        region = [r for r in rows if r.region == shop.region]
        lowest = min(region, key=lambda r: r.revenue)
        total = sum(r.revenue for r in region)
        db.execute(insert(QaLog), [dict(session_id="history", query="昨天营业额", answer="历史记录"*100,
            hit=True, latency_ms=120) for _ in range(5000)])
        db.commit()
        times = []
        for _ in range(5):
            start = perf_counter()
            stats = qa_stats(db)
            times.append((perf_counter()-start)*1000)
            assert stats["hits"] == stats["total"] == 5000
    headers = {}
    for role, password in accounts.items():
        response = client.post("/api/auth/login", json=dict(username=role, password=password))
        response.raise_for_status()
        headers[role] = {"Authorization": "Bearer " + response.json()["access_token"]}

    def request(kind):
        role = "ops" if kind in ("region", "rank") else "manager"
        if kind in ("store", "region"):
            r = client.get("/api/overview", headers=headers[role])
            r.raise_for_status()
            data = r.json()
            assert not data["ops"] and data["date"] == str(day)
            assert data["store_count"] == (1 if kind == "store" else len(region))
            assert abs(data["kpis"][0]["value"] - (shop.revenue if kind == "store" else total)) < .011
            return
        query = {"rank":"昨天营业额最低的店是哪家", "sales":"昨天营业额", "traffic":"昨天客流",
                 "denied":"S0002昨天营业额"}[kind]
        path = "/api/workflows/run?local_only=true" if kind in ("rank", "traffic") else "/api/qa/ask"
        r = client.post(path, headers=headers[role], json=dict(query=query, session_id=uuid4().hex))
        if kind == "denied":
            assert r.status_code == 403 and "¥" not in r.text
            return
        r.raise_for_status()
        data = r.json()
        assert data["hit"] and data["parsed"]["date_range"]["end"] == str(day)
        target = lowest if kind == "rank" else shop
        expected = f"{shop.traffic:,}" if kind == "traffic" else f"¥{target.revenue:,.2f}"
        assert target.name in data["answer_md"] and expected in data["answer_md"]

    def timed(kind):
        start = perf_counter()
        try:
            request(kind)
            error = ""
        except Exception as exc:
            error = kind + ":" + type(exc).__name__
        return (perf_counter()-start)*1000, error

    mix = ["store","sales","region","traffic","store","rank","region","denied"]
    result = dict(backend=cache.backend, stores=len(rows), date=str(day),
                  stats_5000_median_ms=round(sorted(times)[2],2), rounds=[])
    for kind in dict.fromkeys(mix):
        request(kind)
    sustained = []
    def batch(label, workers, jobs):
        before = cache.info()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            start = perf_counter()
            values = list(pool.map(timed, jobs))
            elapsed = perf_counter()-start
        after = cache.info()
        times = sorted(t for t, _ in values)
        errors = Counter(e for _, e in values if e)
        if label == "sustain":
            sustained.extend((job, ms) for job, (ms, _) in zip(jobs, values))
        row = dict(label=label, workers=workers, n=len(jobs), seconds=round(elapsed,3),
            rps=round(len(jobs)/elapsed,2), errors=dict(errors), keys=after["memory_keys"],
            **{k:after[k]-before[k] for k in ("hits","misses","evictions")},
            **{f"p{p}_ms":round(times[ceil(len(times)*p/100)-1],2) for p in (50,95,99)})
        row["by_kind"] = {}
        for kind in dict.fromkeys(jobs):
            durations = sorted(t for job, (t, _) in zip(jobs, values) if job == kind)
            row["by_kind"][kind] = {"n": len(durations), "p95_ms": round(durations[ceil(.95*len(durations))-1],2)}
        print({k:v for k,v in row.items() if k != "by_kind"}, flush=True)
        result["rounds"].append(row)
    for workers in (1,6,12):
        batch("mixed", workers, mix*12)
    cache.invalidate_prefix("overview:")
    batch("cold_burst", 12, ["store"]*48)
    batch("warm", 12, ["store"]*48)
    end = perf_counter()+seconds
    while perf_counter() < end:
        batch("sustain", 12, mix*24)
    if sustained:
        elapsed = sum(r["seconds"] for r in result["rounds"] if r["label"] == "sustain")
        result["sustained"] = dict(seconds=round(elapsed, 3), n=len(sustained),
                                   rps=round(len(sustained)/elapsed, 2))
        for kind in ("all", *dict.fromkeys(mix)):
            values = sorted(t for job, t in sustained if kind == "all" or job == kind)
            result["sustained"][kind] = dict(n=len(values), **{
                f"p{p}_ms":round(values[ceil(len(values)*p/100)-1],2) for p in (50,95,99)})
    result["cache"] = cache.info()
    # 汇总核对日志数，排除 HTTP 已返回但没有持久化的情况。
    writes = 5000 + 3 + sum(
        r["by_kind"].get(k, {}).get("n", 0) for r in result["rounds"]
        for k in ("sales", "traffic", "rank")
    )
    with SessionLocal() as db:
        result["logs_expected"] = writes
        result["logs_actual"] = qa_stats(db)["total"]
    assert result["logs_actual"] == writes
    return result


def main():
    if not __debug__:
        raise SystemExit("禁止以 -O 跳过业务校验")
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--redis", action="store_true", help="使用 PHASE5_REDIS_URL 指定的测试 Redis")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(STOREOPS_SKIP_DOTENV="1", DB_BACKEND="sqlite")
    redis_url = os.getenv("PHASE5_REDIS_URL", "") if args.redis else ""
    if args.redis and not redis_url:
        parser.error("请指定测试环境 PHASE5_REDIS_URL")
    with tempfile.TemporaryDirectory() as directory:
        accounts = prepare(Path(directory)/"load.db", redis_url)
        from app.main import app
        from app.database import engine
        from app.cache import cache
        try:
            if redis_url and cache.backend != "redis":
                raise RuntimeError("Redis 未连接，不能作为 Redis 实测")
            with TestClient(app) as client:
                result = measure(client, accounts, args.seconds)
        finally:
            engine.dispose()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
    if result["cache"]["errors"] or any(r["errors"] for r in result["rounds"]):
        raise SystemExit("存在校验或缓存错误，请核对报告")


if __name__ == "__main__":
    main()
