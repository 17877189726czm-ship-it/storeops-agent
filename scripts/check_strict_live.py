"""只对本地或本机 ngrok 代理已确认转发到 8014 的地址发出验收请求。"""
import json
import os
import re
import runpy
import ssl
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
LOCAL = "http://127.0.0.1:8014"


def active_url():
    tunnels = httpx.get("http://127.0.0.1:4040/api/tunnels", trust_env=False).json()["tunnels"]
    url, = [t["public_url"] for t in tunnels if t["config"]["addr"] == LOCAL
            and re.fullmatch(r"https://[a-z0-9-]+\.ngrok(?:-free)?\.(?:app|dev)", t["public_url"])]
    return url


def check_knowledge(c, status):
    build = runpy.run_path(str(ROOT / "dify/10A0_request.py"))["main"]
    parse = runpy.run_path(str(ROOT / "dify/10B_parse_knowledge.py"))["main"]
    payload = json.loads(build("门店打8.5折需要谁审批？")["request_body"])
    response = status(c.post("knowledge", json=payload), 200)
    result = parse(response.text)
    assert result["status"] == "ok", "10B 未取得有效正文"
    for row in response.json()["records"]:
        if "门店折扣与营销活动审批规范" in row["title"]:
            clause = re.sub(r"\s+", "", row["content"])
            if ("店长" in clause and "8.5折" in clause and "审批" in clause
                    and row["content"].strip() in result["evidence"]):
                print("10A0 → knowledge → 10B 已核对折扣审批条款与来源")
                return
    raise AssertionError("未命中演示库折扣审批正文或来源不符")


def store_users(env):
    mapping = json.loads(env["WORKFLOW_DIFY_USERS"])
    assert isinstance(mapping, dict) and mapping
    assert all(uid and grant == "store:S0145" for uid, grant in mapping.items())
    return list(mapping)


def run(public=False, *, phase17c=False):
    if not __debug__:
        raise RuntimeError("请勿使用 -O")
    env = dotenv_values(ROOT / ".env.dify-strict", interpolate=False)
    if phase17c:
        if public:
            raise ValueError("17C 仅执行本地认证探针")
        mapping = json.loads(env["WORKFLOW_DIFY_USERS"])
        users = [uid for uid, grant in mapping.items() if grant == "store:S0145"]
        assert users and all(users)
    else:
        users = store_users(env)
    print("S0145 绑定数量", len(users))
    if "--bound" in sys.argv:
        assert not any(uid.startswith("probe-") for uid in users), "临时身份尚未替换"
    url = "http://127.0.0.1:8018" if phase17c else (active_url() if public else LOCAL)
    print(url)
    with httpx.Client(base_url=url + "/api/tools/", trust_env=False, follow_redirects=False,
                      verify=ssl.create_default_context(), timeout=15,
                      proxy=os.getenv("HTTPS_PROXY") if public else None,
                      headers={"ngrok-skip-browser-warning":"1"}) as c:
        def status(r, expected):
            print(r.request.url.path, r.status_code)
            assert r.status_code == expected
            return r
        status(c.get("health"), 401)
        c.headers["Authorization"] = "Bearer " + env["WORKFLOW_TOOLS_KEY"]
        status(c.get("health"), 403)
        c.headers["X-Dify-User"] = "unknown-14e"
        status(c.get("health"), 403)
        status(c.post("knowledge", json={"query":"审批制度"}), 403)
        p = dict(region="华东", data_end="2026-12-19", target_date="2026-12-24")
        q = dict(region="华东", date="2026-12-17", start_date="2026-12-17", store_id="S0145")
        for uid in users:
            c.headers["X-Dify-User"] = uid
            assert status(c.get("health"), 200).json()["scope_type"] == "store"
            status(c.post("schedule", json=dict(p, store_id="S0013")), 403)
            r = status(c.post("schedule", json=dict(p, store_id="S0145")), 200)
            assert r.json()["data"]["forecast_orders"] == 112
            status(c.post("metrics/query", json=dict(q, store_id="S0013")), 403)
            status(c.post("metrics/rank", json=q), 403)
            facts = status(c.post("metrics/query", json=q), 200).json()["data"]["facts"]
            assert facts["store_id"] == "S0145" and facts["target"]["revenue"] == 5682.49
        if env.get("WORKFLOW_DATASET_KEY") and env.get("WORKFLOW_DATASET_ID"):
            check_knowledge(c, status)
        else:
            assert "--knowledge" not in sys.argv, "缺少知识库 ID 或专用密钥"
            status(c.post("knowledge", json={"query":"审批制度"}), 503)


if __name__ == "__main__":
    run("--public" in sys.argv, phase17c="--phase17c" in sys.argv)
