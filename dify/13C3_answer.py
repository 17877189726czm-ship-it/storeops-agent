"""Dify 13C3，仅为单日唯一营业额降幅第一名返回追问编号。"""
import json


def main(status_code, body, request_body, endpoint):
    def fail(msg):
        return dict(status="error", answer=msg, store_id="")

    if status_code in (401, 403):
        return fail("认证失败或查询超出授权范围。")
    if status_code != 200:
        return fail("未能完成查询，请检查参数、数据覆盖周期和接口状态。")
    try:
        p, payload = json.loads(request_body), json.loads(body)
        data = payload["data"]
        text = data["answer_md"].strip()
        if payload.get("success") is not True or not text:
            return fail("经营服务未返回有效结果。")
        if data.get("hit") is not True:
            return fail(text)
        title = {"rank": "门店排名", "trend": "经营趋势", "compare": "相邻周期对比"}[endpoint]
        period = p["start_date"] + " 至 " + p["date"]
        scope = p.get("store_id") or p["region"] + "区"
        lines = [f"**{title} · {scope} · {period}**", text]
        facts = data["facts"]
        store = ""
        if endpoint == "rank":
            rows = facts["top"]
            lines.append("排名对应门店编号（按顺序） " + "、".join(r["store_id"] for r in rows))
            if (p["start_date"] == p["date"] and p["metrics"] == ["revenue"]
                    and p["rank_by"] == "change" and p["sort"] == "asc" and p["limit"] == 1
                    and len(rows) == 1 and rows[0]["changes"]["revenue_chg"] < 0):
                if facts.get("unique_first") is True:
                    store = rows[0]["store_id"]
                elif facts.get("unique_first") is False:
                    lines.append("最大降幅有并列，仅展示其中一家。请指定门店再诊断。")
        if endpoint == "compare":
            lines.append(f"上期范围为 {facts['previous_start']} 至 {facts['previous_end']}。")
        lines.append("来源：FastAPI · SQLite 演示库")
        return dict(status="ok", answer="\n\n".join(lines), store_id=store)
    except (ValueError, KeyError, TypeError, AttributeError):
        return fail("请检查接口返回和 13C1 的变量绑定。")
