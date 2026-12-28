"""第 17A 阶段：固定快照上测量本地经营复盘，不调用外部服务。"""
import argparse
import hashlib
import json
import math
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import local
from time import perf_counter

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool
from start_local_workflow import configure

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 19)


def benchmark(path):
    os.environ["STOREOPS_SKIP_DOTENV"] = "1"
    configure(path)
    from app.services.review import generate_review
    from app.services.metrics import get_latest_date

    source = (ROOT / "data/local_workflow.db").as_uri() + "?mode=ro"
    engine = create_engine("sqlite://", poolclass=QueuePool, pool_size=4, creator=lambda: sqlite3.connect(
        source, uri=True, check_same_thread=False))
    counter = local()

    @event.listens_for(engine, "before_cursor_execute")
    def count(*_):
        counter.n = getattr(counter, "n", 0) + 1

    def run(case):
        scope, value, period = case
        counter.n = 0
        start = perf_counter()
        with Session(engine) as db:
            report = generate_review(db, scope_type=scope, scope_value=value,
                                     period_type=period, end_date=DAY, use_llm=False, persist=False)
        elapsed = (perf_counter()-start)*1000
        fingerprint = hashlib.sha256(json.dumps(report, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return elapsed, counter.n, fingerprint, report["stats"]["store_count"]

    result = {}
    try:
        with Session(engine) as db:
            if get_latest_date(db) != DAY:
                raise ValueError("请核对固定快照的截止日")
        for scope, value in (("store","S0145"),("region","华东"),("group","")):
            for period in ("daily","weekly"):
                case = (scope, value, period)
                _, sql, digest, stores = run(case)
                row = dict(sql=sql, digest=digest, stores=stores)
                for workers in (1,4):
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        results = list(pool.map(run, [case]*24))
                    if any(r[1:] != (sql,digest,stores) for r in results):
                        raise RuntimeError(f"{case} 重复执行结果不一致")
                    times = sorted(r[0] for r in results)
                    row[str(workers)] = dict(n=len(times), median_ms=round(median(times),2),
                                             p95_ms=round(times[math.ceil(len(times)*.95)-1],2))
                result[scope+"_"+period] = row
    finally:
        engine.dispose()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = benchmark(Path(tmp)/"isolated.db")
    if args.baseline:
        old = json.loads(args.baseline.read_text(encoding="utf8"))
        for key, row in result.items():
            if row["digest"] != old[key]["digest"] or row["stores"] != old[key]["stores"]:
                raise SystemExit(f"{key} 与基准报告不一致")
            if row["sql"] > old[key]["sql"]:
                raise SystemExit(f"{key} 查询次数增加")
    if args.output:
        with args.output.open("x", encoding="utf8") as stream:
            json.dump(result, stream, indent=2)
    for key,row in result.items():
        print(key, row["stores"], row["sql"], row["1"], row["4"])
