"""本地单店问数计时。使用独立 SQLite、登录账号及模型调用计数器。"""
import json
import os
import tempfile
from math import ceil
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from start_phase5 import prepare


def measure(client, password):
    from app.cache import cache
    from app.database import SessionLocal
    from app.models import DailyMetric
    from app.services.metrics import get_latest_date

    with SessionLocal() as db:
        day = get_latest_date(db)
        revenue = db.scalar(select(DailyMetric.revenue).filter_by(store_id="S0001", biz_date=day))
    token = client.post("/api/auth/login", json=dict(username="manager", password=password)).json()["access_token"]
    headers = {"Authorization":"Bearer " + token}
    result = {"date":str(day), "backend":cache.backend, "model":"disabled", "pairs":50}
    durations = {"miss":[], "hit":[]}
    for _ in range(result["pairs"]):
        cache.invalidate_prefix("diag:")
        for expected in durations:
            start = perf_counter()
            response = client.post("/api/qa/ask", headers=headers,
                json={"session_id":uuid4().hex, "query":"昨天本店营业额是多少"})
            elapsed = (perf_counter()-start)*1000
            response.raise_for_status()
            data = response.json()
            timing = data["timings"]
            if (not data["hit"] or timing["summary_cache"] != expected or timing["parse_calls"]
                    or timing["narrative_ms"] or data["parsed"]["date_range"]["end"] != str(day)
                    or f"¥{revenue:,.2f}" not in data["answer_md"]):
                raise ValueError("问答金额、日期、调用次数或缓存状态不符")
            durations[expected].append(elapsed)
    for key, values in durations.items():
        values.sort()
        result[key] = {f"p{p}_ms":round(values[ceil(len(values)*p/100)-1],2) for p in (50,95,100)}
    return result


def main():
    os.environ.update(STOREOPS_SKIP_DOTENV="1", DB_BACKEND="sqlite")
    with tempfile.TemporaryDirectory() as folder:
        password = prepare(Path(folder)/"latency.db")["manager"]
        from app.main import app
        from app.database import engine
        try:
            with TestClient(app) as client:
                result = measure(client, password)
        finally:
            engine.dispose()
    output = Path(__file__).resolve().parents[1]/"eval/reports/qa-latency.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf8")
    print(result)


if __name__ == "__main__":
    main()
