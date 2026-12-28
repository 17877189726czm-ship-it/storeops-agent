"""8014 单店只读回归。仅向回环地址发送请求，报告不保存请求和响应正文。"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime

import httpx
from dotenv import dotenv_values

from check_dify_14d import ROOT, bench
from check_strict_live import store_users


def scenarios():
    day, cutoff, target = "2026-12-17", "2026-12-19", "2026-12-24"
    store = dict(region="华东", store_id="S0145")
    plan = dict(store, data_end=cutoff, target_date=target)
    yield "metrics/query", dict(store, date=day, start_date=day)
    for op in ("trend", "compare"):
        yield "metrics/" + op, dict(store, date=day, start_date="2026-12-13")
    yield "diagnosis", dict(store, date=day)
    yield "schedule", plan
    yield "inventory", dict(store, data_end=cutoff, mode="stock")
    yield "inventory", dict(plan, mode="plan")
    for period, start in (("daily", day), ("weekly", "2026-12-11")):
        yield "review", dict(store, period=period, start_date=start, end_date=day, data_end=cutoff)
    yield "multi_task", dict(plan, current_date="2026-12-23", history=day,
                             tasks=["diagnose", "schedule", "inventory"])


def verify(path, body, data):
    assert data and data.get("hit", True), path
    if path == "metrics/query":
        assert data["facts"]["store_id"] == body["store_id"]
        assert data["facts"]["target"]["revenue"] == 5682.49
    elif path == "diagnosis":
        assert data["facts"]["store_id"] == body["store_id"]
    elif path == "review":
        assert data["stats"]["scope_value"] == body["store_id"]
        assert data["stats"]["store_count"] == 1
    elif path == "schedule":
        assert data["store_id"] == body["store_id"] and data["forecast_orders"] == 112
    elif path == "multi_task":
        assert data["store_id"] == body["store_id"] and not data["errors"]
        assert set(data["steps"]) == set(body["tasks"])
        assert data["steps"]["schedule"]["forecast_orders"] == data["steps"]["inventory"]["forecast_orders"] == 112


def cross_check(cases):
    results = {path: result["data"] for path, _, result in cases if path != "inventory"}
    inv = {r["data"]["mode"]: r["data"] for path, _, r in cases if path == "inventory"}
    uri = (ROOT / "data/local_workflow.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for start, end, period in (("2026-12-08", "2026-12-12", "previous"),
                                   ("2026-12-13", "2026-12-17", "current")):
            n, revenue = db.execute(
                "SELECT count(*), round(sum(revenue),2) FROM daily_metrics "
                "WHERE store_id=? AND biz_date BETWEEN ? AND ?", ("S0145", start, end)
            ).fetchone()
            assert n == 5 and results["metrics/compare"]["facts"][period]["revenue"] == revenue
            if period == "current":
                assert results["metrics/trend"]["facts"]["total"]["revenue"] == revenue
        expected = {item: f"{qty:g} {unit}" for item, qty, unit in db.execute(
            "SELECT ingredient, stock_qty, unit FROM inventory_items WHERE store_id=?", ("S0145",))}
    assert expected and len(inv["stock"]["rows"]) == len(expected)
    assert {r["item"]: r["stock"] for r in inv["stock"]["rows"]} == expected
    assert all(i["store_id"] == "S0145" for i in inv.values())
    assert inv["plan"]["forecast_orders"] == 112 and inv["plan"]["rows"]
    assert inv["plan"]["rows"] == results["multi_task"]["steps"]["inventory"]["purchase"]


def capture(c):
    cases = []
    denied = 0
    for path, body in scenarios():
        response = c.post(path, json=body)
        assert response.status_code == 200, (path, response.status_code)
        result = response.json()
        assert result.get("success") is True, path
        verify(path, body, result["data"])
        cases.append((path, response.request.content, result))
        for store in ("S0013", ""):
            assert c.post(path, json=dict(body, store_id=store)).status_code == 403, path
            denied += 1
        assert c.post(path, json=body, headers={"X-Dify-User": "unknown-14f"}).status_code == 403, path
        denied += 1
    assert c.post("metrics/rank", json=dict(region="华东", store_id="S0145", date="2026-12-17")).status_code == 403
    cross_check(cases)
    return cases, denied + 1


def main():
    if not __debug__:
        raise RuntimeError("请启用断言")
    env = dotenv_values(ROOT / ".env.dify-strict", interpolate=False)
    users = store_users(env)
    assert not any(uid.startswith("probe-") for uid in users)
    uid = users[0]  # 14F 保持单账号回放，多身份检查见 check_strict_live。
    report = dict(started=datetime.now().astimezone().isoformat(), port=8014)
    with httpx.Client(base_url="http://127.0.0.1:8014/api/tools/", trust_env=False, timeout=15,
                      headers={"Authorization": "Bearer " + env["WORKFLOW_TOOLS_KEY"],
                               "X-Dify-User": uid}, follow_redirects=False) as c:
        cases, report["denied"] = capture(c)
        report["cases"] = len(cases)
        report["runs"] = [bench(c, cases, workers) for workers in (1, 4, 12)]
    output = ROOT / "eval/reports/phase14f.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf8")
    if any(run["errors"] or run["max_ms"] >= 15000 for run in report["runs"]):
        raise SystemExit("存在回放差异或超时，请检查报告")


if __name__ == "__main__":
    main()
