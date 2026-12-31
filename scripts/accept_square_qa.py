"""Run the six-order acceptance scenario through the actual FastAPI routes, without startup jobs."""
import getpass
import argparse
import json
import time
from datetime import date
import secrets
import sys
from pathlib import Path
from fastapi.testclient import TestClient

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PATH = "/api/qa/square"


def verify(client, loc, day, use_dify=False):
    sid = secrets.token_hex(16)
    cases = [
        (day + "收了多少钱？", "gross_cents", 14479),
        ("扣除退款后呢？", "net_cents", 12482),
        ("退款了多少？", "refunded_cents", 1997),
        ("还有多少待退？", "pending_cents", 0),
        ("一共成交了多少笔订单？", "paid_orders", 6),
        ("卖出了多少份？", "sold", 21),
        ("目前还剩多少库存？", "inventory", "462"),
        ("库存和销售什么时候更新？", "freshness", None),
    ]
    rows = []
    for question, metric, value in cases:
        started = time.monotonic()
        response = client.post(PATH, json=dict(session_id=sid, location_id=loc, query=question, use_dify=use_dify))
        response.raise_for_status()
        result = response.json()
        rows.append(dict(metric=metric, provider=result["provider"], fallback=result["fallback_reason"],
                         ms=round(1000*(time.monotonic()-started))))
        print(question, result["answer"], rows[-1], flush=True)
        if not (result["hit"] and result.get("value") == value and result["metric"] == metric
                and result["location_id"] == loc and result["currency"] == "USD"
                and result["sales_updated_at"] and result["inventory_updated_at"]
                and (metric in ("freshness", "inventory") or result["business_date"] == day)):
            raise RuntimeError("与原 6 笔验收数据不一致，请检查数据是否有变动。")
    print("Square 连续问答核验通过 8/8。")
    if use_dify:
        count = sum(r["provider"] == "dify" for r in rows)
        print(f"Dify 有效参与 {count}/7，更新时间由本地查询。")
        target = Path(__file__).resolve().parents[1] / "eval/reports/square-live.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(rows, indent=2), encoding="utf8")
        if not count:
            raise RuntimeError("业务值正确，但没有有效的 Dify 返回，不能算作模型联调通过。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dify", action="store_true", help="使用已配置的 Dify 逐轮验证指标选择")
    parser.add_argument("--location")
    parser.add_argument("--day", type=date.fromisoformat, default=date(2026, 12, 31))
    args = parser.parse_args()
    from app.main import app
    from app.config import settings
    if args.dify and not (settings.dify_base_url and settings.dify_api_key):
        sys.exit("缺少 DIFY_BASE_URL 或 DIFY_API_KEY，未调用模型。")
    client = TestClient(app, client=("127.0.0.1", 41000), raise_server_exceptions=False)
    try:
        if settings.auth_enabled:
            login = client.post("/api/auth/login", json={"username": input("应用账号："),
                                "password": getpass.getpass("应用登录密码：")})
            login.raise_for_status()
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        response = client.get(PATH)
        response.raise_for_status()
        locations = response.json()["locations"]
        if args.location:
            locations = [loc for loc in locations if loc == args.location]
        if len(locations) != 1:
            sys.exit("需要一个已授权的门店，请核对数据库、登录权限或显式选择门店后再验收。")
        verify(client, locations[0], args.day.isoformat(), args.dify)
    finally:
        if "Authorization" in client.headers:
            client.post("/api/auth/logout")
        client.close()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f"核验未完成（{type(error).__name__}），请检查应用数据库及账号权限。")
