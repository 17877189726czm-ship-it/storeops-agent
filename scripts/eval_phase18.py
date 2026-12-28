"""18 阶段离线评测。固定种子与日期，使用进程私有 SQLite。"""
import argparse
import hashlib
import json
import math
import os
import runpy
import sys
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.eval_phase4 import evaluate, RETRIEVAL

END = date(2026, 12, 19)


class DemoDate(date):
    @classmethod
    def today(cls):
        return END + timedelta(days=1)


def timing(samples):
    ordered = sorted(samples)
    def percentile(p):
        return round(ordered[math.ceil(len(ordered)*p)-1]/1e6, 4)
    return dict(n=len(samples), p50_ms=percentile(.5), p95_ms=percentile(.95))


def memory_cases():
    resolve = runpy.run_path(str(ROOT/"dify/12A_resolve.py"))["main"]
    state = dict(scope=["manager","store","S0145"], store="S0145", history="2026-12-17",
                 target="2026-12-24", day="2026-12-20", cutoff=str(END), source="db")
    def ask(q, mem):
        return resolve(q, mem, *state["scope"], state["day"], state["cutoff"])
    cases = [
        ("为什么下降？", {}, "诊断 S0145 2026-12-17 的营业额异常，分析下降原因"),
        ("备货呢？", {}, "请给 S0145 生成2026-12-24的备货建议"),
        ("排班呢？", {}, "请给 S0145 生成2026-12-24的排班建议"),
        ("明天排班呢", {}, "请给 S0145 生成明天的排班建议"),
        ("排班和备货呢", {}, "请给 S0145 生成2026-12-24的排班和备货建议"),
        ("日报呢", {}, "生成 S0145 在 2026-12-17 的经营日报"),
        ("周报呢", {}, "生成 S0145 最近7天的经营周报"),
        ("备货呢", {"store":"S0001"}, None),
        ("排班呢", {"day":"2026-12-18"}, None),
        ("日报呢", {"cutoff":"2026-12-18"}, None),
        ("为什么下降", {"scope":["ops","region","华东"]}, None),
        ("S0001排班呢", {}, None),
        ("打折谁审批", {}, None)]
    result = {}
    for i, (q, change, expected) in enumerate(cases, 1):
        res = ask(q, json.dumps(dict(state, **change)))
        result[f"{i}-{q}"] = res["resolved_query"] == (expected or q) and bool(res["retry_memory"]) == bool(expected)
    first = ask("排班呢", json.dumps(state))
    retry = ask("排班呢", first["retry_memory"])
    result["同题只重试一次"] = bool(first["retry_memory"]) and not retry["retry_memory"] and retry["resolved_query"] == first["resolved_query"]
    result["换题不继承"] = ask("备货呢", first["retry_memory"])["resolved_query"] == "备货呢"
    return result


def facts(db):
    from app.services.tool_executor import execute, Params
    from sqlalchemy import text
    results, times = {}, []
    render = runpy.run_path(str(ROOT/"dify/13B3_answer.py"))["main"]
    for store in ("S0001","S0007","S0013","S0145"):
        scope = dict(type="store", value=store)
        for offset in range(7):
            day = END - timedelta(days=offset)
            row = db.execute(text("select revenue, orders, traffic from daily_metrics where store_id=:s and biz_date=:d"),
                             dict(s=store,d=day.isoformat())).one()
            start = perf_counter_ns()
            answer = execute(db, "metrics/query", Params(store_id=store,date=day), scope)
            times.append(perf_counter_ns()-start)
            data = answer["facts"]
            expected = dict(revenue=row.revenue, orders=row.orders, traffic=row.traffic,
                            avg_ticket=row.revenue/row.orders)
            request = dict(store_id=store, date=str(day), start_date=str(day), metrics=["revenue"])
            rendered = render(200, json.dumps(dict(success=True,data=answer)), json.dumps(request))
            results[f"{store}/{day}"] = bool(rendered["status"] == "ok" and
                f"营业额 **{row.revenue:,.2f} 元**" in rendered["answer"] and
                answer["hit"] and data["store_id"] == store and
                all(round(v,2) == data["target"][k] for k,v in expected.items()))
    return results, timing(times)


def benchmark(db):
    from app.services.knowledge import search_docs, build_index
    build_index.cache_clear()
    start = perf_counter_ns()
    search_docs(db, RETRIEVAL[0][0])
    cold = perf_counter_ns()-start
    times, signature = [], hashlib.sha256()
    for _ in range(30):
        for q, _ in RETRIEVAL:
            start = perf_counter_ns()
            hits = search_docs(db, q)
            times.append(perf_counter_ns()-start)
            signature.update(json.dumps([(h["chunk_id"],h["score"],h["snippet"]) for h in hits]).encode())
    return dict(**timing(times), cold_ms=round(cold/1e6,4), digest=signature.hexdigest())


def assess(db):
    # 让相对日期与固定快照对齐，仅影响此离线评测进程。
    with patch("app.services.nlu.date", DemoDate), patch("app.services.dialogue.date", DemoDate), \
            patch("app.services.workflows.date", DemoDate), patch("app.services.qa.date", DemoDate):
        raw = evaluate(db)
    qa = raw["qa"]
    tests = {"问数全字段": (qa["passed"],qa["total"]),
             "意图": tuple(qa["field_accuracy"]["intent"][k] for k in ("passed","total"))}
    details = {"追问与隔离": memory_cases()}
    details["经营对账"], query_time = facts(db)
    for key, field in [("检索首位","position"),("检索前三","position"),("首段证据","evidence_hit")]:
        details[key] = {r["query"]: (r[field]==1 if key=="检索首位" else bool(r[field]))
                        for r in raw["retrieval"] if r[field] is not None}
    details["任务编排"] = {r["query"]:r["passed"] for r in raw["workflows"]}
    tests.update({k:(sum(v.values()),len(v)) for k,v in details.items()})
    failed = {k:[q for q,ok in v.items() if not ok] for k,v in details.items()}
    failed["问数全字段"] = [r["id"] for r in qa["failures"]]
    return dict(mode="offline", end=str(END), metrics={k:dict(passed=a,total=b,pct=round(100*a/b,2))
                for k,(a,b) in tests.items()}, failures={k:v for k,v in failed.items() if v},
                query=query_time, retrieval=benchmark(db))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"eval/reports/phase18.json")
    parser.add_argument("--baseline", type=Path, help="对照优化前的本地检索结果和耗时")
    args = parser.parse_args()
    os.environ.update(STOREOPS_SKIP_DOTENV="1", DATABASE_URL="sqlite:///:memory:", REDIS_URL="", DIFY_API_KEY="",
                      DASHSCOPE_API_KEY="", DIFY_CHATFLOW_KEY="", WORKFLOW_CLOUD_ENABLED="false",
                      SYNC_ENABLED="false", SCHEDULER_ENABLED="false", WECOM_WEBHOOK_URL="")
    from app.database import init_db, SessionLocal, engine
    from app.seed import seed_database
    from app.services.diagnosis import ensure_diagnosis_backfill
    if engine.url.database != ":memory:" or engine.dialect.name != "sqlite":
        raise RuntimeError("仅允许内存库")
    init_db()
    with SessionLocal() as db:
        seed_database(db, num_stores=150, days=42, seed=42, end_date=END)
        ensure_diagnosis_backfill(db, days=7)
        report = assess(db)
    if args.baseline:
        old = json.loads(args.baseline.read_text(encoding="utf8"))["retrieval"]
        new = report["retrieval"]
        report["comparison"] = {key:round(100*(1-new[key]/old[key]),2)
                                for key in ("p50_ms","p95_ms")}
        if old["digest"] != new["digest"]:
            report["failures"]["检索输出变化"] = ["复核证据、得分与顺序"]
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(report)
    return int(bool(report["failures"]))


if __name__ == "__main__":
    sys.exit(main())

