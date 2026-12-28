"""独立运行时检查本机，隧道启动器也可复用同一组验收。"""
import sqlite3
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def verify(c, key=None):
    if not __debug__:
        raise RuntimeError("请不要使用 -O 跳过检查")
    assert c.get("health").status_code == 401
    assert c.post("metrics/query", json={}).status_code == 401
    if key is None:
        key = dotenv_values(ROOT / ".env.dify-metrics", interpolate=False)["WORKFLOW_TOOLS_KEY"]
    c.headers["Authorization"] = "Bearer " + key
    assert c.get("health").json() == {"ok": True, "scope_type": "region"}
    assert c.post("schedule", json={}).status_code == 422
    assert c.post("inventory", json={}).status_code == 422
    assert c.post("review", json={}).status_code == 422
    assert c.post("multi_task", json={}).status_code == 422
    assert c.post("forecast", json={}).status_code == 404
    assert c.post("metrics/query", json={"region": "华南"}).status_code == 403
    assert c.post("metrics/query", json={"scope_type": "group"}).status_code == 422
    print("鉴权、范围、未开放路由和额外字段校验通过")
    db = sqlite3.connect((ROOT / "data/local_workflow.db").as_uri() + "?mode=ro", uri=True)
    try:
        day = db.execute("SELECT max(biz_date) FROM daily_metrics").fetchone()[0]
        n, total = db.execute(
            "SELECT count(*), round(sum(d.revenue),2) FROM daily_metrics d "
            "JOIN stores s ON s.id=d.store_id WHERE s.region=? AND d.biz_date=?",
            ("华东", day)).fetchone()
    finally:
        db.close()
    for op in ("query", "rank", "trend", "compare"):
        payload = dict(region="华东", date=day, dimension="none", metrics=["revenue"])
        if op == "rank":
            payload.update(dimension="store", rank_by="change", sort="asc", limit=1)
        r = c.post("metrics/" + op, json=payload)
        r.raise_for_status()
        data = r.json()["data"]
        assert data["answer_md"]
        if op == "query":
            assert n and data["facts"]["target"]["revenue"] == total
            print(f"{day} 华东 {n} 店，营业额 {total:,.2f} 元，与独立 SQL 一致")
        print(op, r.status_code)


def main():
    with httpx.Client(base_url="http://127.0.0.1:8013/api/tools/", trust_env=False, timeout=15) as c:
        verify(c)


if __name__ == "__main__":
    main()
