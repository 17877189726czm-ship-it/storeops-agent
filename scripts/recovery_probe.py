"""Injected via stdin only into an isolated acceptance container."""
import secrets
import sys

import httpx
from sqlalchemy import select


def require(ok):
    if not ok:
        raise RuntimeError("recovery check failed")


def verify(client, stage, headers, amount, sid):
    path = "/api/qa/ask"
    question = {"query": "昨天本店营业额是多少", "session_id": sid}
    result = client.post(path, headers=headers, json=question)
    if stage == "mysql_down":
        require(result.status_code == 503 and "¥" not in result.text and "未能确认" in result.text)
    else:
        require(result.status_code == 200 and result.json()["hit"])
        require(amount in result.json()["answer_md"].replace(",", ""))
        other = client.post(path, headers=headers, json={**question, "query": "S0002昨天营业额"})
        require(other.status_code == 403 and "¥" not in other.text)
    degraded = stage in ("mysql_down", "redis_down", "redis_online")
    require(client.get("/readyz").status_code == (503 if degraded else 204))


def main(stage, previous):
    from app.auth import provision
    from app.config import settings
    from app.database import engine, SessionLocal
    from app.models import DailyMetric
    from app.services.metrics import get_latest_date

    require(engine.url.get_backend_name() == "mysql" and engine.url.host == "mysql"
            and engine.url.database == "storeops_acceptance" and engine.url.username == "probe"
            and settings.auth_enabled and settings.auto_seed and not settings.sync_enabled
            and not settings.dify_api_key and not settings.dashscope_api_key)
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=35) as client:
        if stage == "baseline":
            with SessionLocal() as db:
                credentials = dict(username=secrets.token_hex(8), password=secrets.token_urlsafe(22))
                provision(db, **credentials, role="manager", value="S0001")
                revenue = db.scalar(select(DailyMetric.revenue).filter_by(
                    store_id="S0001", biz_date=get_latest_date(db)))
                session = client.post("/api/auth/login", json=credentials)
                require(session.status_code == 200)
                state = dict(sid=secrets.token_hex(12), token=session.json()["access_token"], amount=f"{revenue:.2f}")
        else:
            state = previous
        verify(client, stage, {"Authorization": "Bearer " + state["token"]}, state["amount"], state["sid"])
        if stage == "baseline":
            import json
            print(json.dumps(state))
        print("PASS")


if __name__ == "__main__":
    main(sys.argv[1], globals().get("previous"))
