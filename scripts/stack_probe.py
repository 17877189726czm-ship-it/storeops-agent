"""仅在临时验收容器内运行。业务断言可复用于隔离的 TestClient。"""
import json
import sys
import secrets
import time
from uuid import uuid4

from sqlalchemy import select


def require(ok, stage):
    if not ok:
        raise RuntimeError(stage)


def verify(client, db, headers, *, cloud=False, shared_cache=False, report=None, rounds=1):
    from app.cache import cache
    from app.models import DailyMetric, QaLog, Store
    from app.services.metrics import get_latest_date

    require(client.get("/readyz").status_code == 204, "readiness")
    require(client.get("/api/overview").status_code == 401, "anonymous")
    latest = get_latest_date(db)
    shop = db.get(Store, "S0001")
    row = db.scalar(select(DailyMetric).filter_by(store_id=shop.id, biz_date=latest))
    require(row is not None, "fixture")
    region = db.execute(select(Store, DailyMetric).join(DailyMetric, Store.id == DailyMetric.store_id)
                        .where(Store.region == shop.region, DailyMetric.biz_date == latest)).all()
    lowest, low = min(region, key=lambda pair: pair[1].revenue)
    db.commit()
    manager = headers["manager"]
    other = client.post("/api/qa/ask", headers=manager, json={"query":"S0002昨天营业额"})
    require(other.status_code == 403 and "¥" not in other.text, "scope")
    if report is None:
        report = {}
    report["direct"] = []
    for repeat in range(2):
        start = time.perf_counter()
        resp = client.post("/api/qa/ask", headers=manager,
                           json={"query":"昨天本店营业额是多少", "session_id":uuid4().hex})
        elapsed = round((time.perf_counter()-start)*1000, 2)
        require(resp.status_code == 200, "direct_http")
        answer = resp.json()
        timing = answer["timings"]
        require(answer["hit"] and answer["mode"] == answer["narrative_mode"] == "rule"
                and not timing["parse_calls"] and not timing["narrative_ms"], "direct_routing")
        require(shop.name in answer["answer_md"] and f"{row.revenue:.2f}" in answer["answer_md"].replace(",", "")
                and answer["parsed"]["date_range"]["end"] == str(latest), "direct_value")
        if repeat:
            require(timing["summary_cache"] == "hit", "direct_cache")
        report["direct"].append({"ms":elapsed, **timing, "under_1s":elapsed < 1000})
    report["samples"] = []
    cases = [("ops", "昨天营业额最低的店是哪家", lowest, low.revenue, "/api/workflows/run?local_only=true")]
    cases += [("manager", "请结合历史基线解读昨天本店营业额", shop, row.revenue, "/api/qa/ask")] * rounds
    for role, query, store, amount, path in cases:
        start = time.perf_counter()
        preview_ms = first_text_ms = None
        with client.stream("POST", path, headers={**headers[role], "Accept":"application/x-ndjson"},
                           json={"query":query, "session_id":uuid4().hex}) as resp:
            require(resp.status_code == 200, role+"_http")
            if "application/x-ndjson" in resp.headers.get("content-type", ""):
                data = None
                for line in resp.iter_lines():
                    event = json.loads(line)
                    if "preview" in event:
                        preview_ms = round(1000*(time.perf_counter()-start))
                        require(store.name in event["preview"] and
                                f"{amount:.2f}" in event["preview"].replace(",", ""), "preview_value")
                    if event.get("delta", "").strip() and first_text_ms is None:
                        first_text_ms = round(1000*(time.perf_counter()-start))
                    if "result" in event:
                        data = event["result"]
                require(data, "stream_incomplete")
            else:
                data = json.loads(resp.read())
        ms = round(1000*(time.perf_counter()-start))
        require(data["hit"] and data["parsed"]["date_range"]["end"] == str(latest), role+"_date")
        answer = data["answer_md"].replace(",", "")
        require(store.name in answer and f"{amount:.2f}" in answer, role+"_answer")
        log = db.get(QaLog, data["log_id"])
        require(log and log.hit and log.role == role and log.query == query, role+"_log")
        if shared_cache:
            prefix = "qa:session:" if role == "manager" else "workflow:"
            key = prefix + log.session_id
            require(cache.backend == "redis" and cache.get_json(key) and
                    cache._redis.ttl(cache._prefix + key) > 0, role+"_redis")
        db.commit()
        report[role] = {"intent":data.get("intent"), "ms":ms, "parse":data["mode"], "answer":data["narrative_mode"],
                        "preview_ms":preview_ms, "timings":data.get("timings")}
        if role == "manager":
            report[role].update(under_5s=ms < 5000, first_text_ms=first_text_ms,
                                preview_under_2s=preview_ms is not None and preview_ms < 2000)
            report["samples"].append(report[role])
            if cloud:
                require(data["narrative_mode"] == "dify", "dify_fallback")
                require(data["mode"] == "rule" and data["timings"]["route"] == "store_brief"
                        and data["timings"]["parse_calls"] == 0, "extra_parse")
                require(preview_ms is not None, "missing_preview")
    samples = report["samples"]
    report["performance"] = dict(rounds=len(samples), under_5s=sum(x["under_5s"] for x in samples),
                                 preview_under_2s=sum(x["preview_under_2s"] for x in samples),
                                 with_delta=sum(x["first_text_ms"] is not None for x in samples))
    for token in headers.values():
        require(client.post("/api/auth/logout", headers=token).status_code == 200, "logout")
        require(client.get("/api/overview", headers=token).status_code == 401, "revocation")
    return report


def main(report):
    import httpx
    from app.auth import provision
    from app.cache import cache
    from app.config import settings
    from app.database import engine, SessionLocal
    from app.models import Store

    require(engine.url.get_backend_name() == "mysql" and engine.url.host == "mysql"
            and engine.url.database == "storeops_acceptance" and engine.url.username == "probe"
            and settings.auth_enabled and settings.auto_seed and not settings.sync_enabled, "isolation")
    require(cache.backend == "redis" and cache.ready(), "redis")
    with SessionLocal() as db, httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=200) as client:
        headers = {}
        for role, scope in [("manager","S0001"), ("ops",db.get(Store, "S0001").region)]:
            password = secrets.token_urlsafe(24)
            provision(db, role, password, role, scope)
            resp = client.post("/api/auth/login", json=dict(username=role, password=password))
            require(resp.status_code == 200, "login")
            headers[role] = {"Authorization":"Bearer "+resp.json()["access_token"]}
        print(json.dumps(verify(client, db, headers, cloud=bool(settings.dify_api_key), shared_cache=True, report=report, rounds=int(sys.argv[1]) if len(sys.argv)>1 else 1)))


if __name__ == "__main__":
    report = {}
    try:
        main(report)
    except Exception as exc:
        print(json.dumps({**report, "failed":str(exc) if type(exc) is RuntimeError and str(exc).isidentifier()
                          else type(exc).__name__}))
        raise SystemExit(1) from None
