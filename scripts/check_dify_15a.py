"""对已运行的 8016 做真实联调。只输出用例名和耗时，不打印令牌和回复正文。"""
from getpass import getpass
from uuid import uuid4

import httpx


def verify(c):
    path = "/api/workflows/chatflow"
    sid = uuid4().hex
    assert c.get(path).raise_for_status().json()["available"], "账号未开通云端工作流"
    assert c.get("/api/auth/me").raise_for_status().json()["scope"] == {"type": "store", "value": "S0145"}

    def ask(name, question, continued, expected):
        r = c.post(path, json={"query": question, "session_id": sid})
        assert r.status_code == 200, (name, r.status_code)
        data = r.json()
        assert data["mode"] == "chatflow" and data["session_id"] == sid
        assert data["parsed"]["continued"] is continued, name
        assert data["parsed"]["scope_value"] == "S0145"
        assert all(part in data["answer_md"] for part in expected), name + " 回复内容不符合预期"
        if name in ("本店问数", "原因追问"):
            visual = data.get("visual") or {}
            assert visual.get("store") == "S0145" and visual["period"] == "2026-12-17", name + " 图表范围错误或缺失"
            assert len(visual["metrics"]) == len(data["table"]["rows"]) == 7
            revenue = next(m for m in visual["metrics"] if m["key"] == "revenue")
            assert revenue["value"] == revenue["values"][-1] == 5682.49
            assert revenue["baseline"] == 6015.68 and revenue["delta"] == -5.54
            assert visual["dates"][-1] == "2026-12-17" and len(visual["dates"]) == 7
        else:
            assert "visual" not in data and "table" not in data
        print(name, data["latency_ms"], "ms")

    r = c.post(path, json={"query": "查询S0013的营业额", "session_id": sid})
    assert r.status_code == 403
    print("跨店请求被拒绝 403")
    ask("本店问数", "查询S0145在2026年12月17日的营业额", False, ["S0145", "2026-12-17", "5,682.49"])
    ask("原因追问", "为什么下降？", True, ["经营诊断", "S0145", "2026-12-17", "5,682.49"])
    c.post(f"/api/qa/sessions/{sid}/reset").raise_for_status()
    ask("重置后查审批制度", "按营销规范，门店打8.2折需要谁审批？", False,
        ["区域运营", "门店折扣与营销活动审批规范"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请启用断言")
    with httpx.Client(base_url="http://127.0.0.1:8016", trust_env=False, timeout=60) as client:
        login = client.post("/api/auth/login", json={"username": "demo15a", "password": getpass("本机联调密码 ")})
        client.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["access_token"]
        try:
            verify(client)
        finally:
            client.post("/api/auth/logout").raise_for_status()
