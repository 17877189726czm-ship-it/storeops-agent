"""使用 facts.target 的数值直接回答，避免从展示文字反推金额。"""
import json
import math


def main(status_code, body, request_body):
    def fail(msg):
        return dict(status="error", answer=msg, store_id="")

    if status_code in (401, 403):
        return fail("接口鉴权失败或门店超出授权范围。")
    if status_code != 200:
        return fail("经营查询未完成，请检查日期、接口及授权范围。")
    try:
        p = json.loads(request_body)
        payload = json.loads(body)
        data = payload["data"]
        if payload.get("success") is not True or data.get("hit") is not True:
            return fail("未查到匹配的经营数据，请核对日期和门店。")
        facts = data["facts"]
        store = p.get("store_id", "")
        if store and (facts.get("is_single_store") is not True or facts.get("store_id") != store
                      or facts.get("time") != p["date"]):
            return fail("返回门店或营业日期不匹配，请核对查询范围。")
        target = facts["target"]
        labels = dict(revenue=("营业额", "元"), orders=("订单量", "单"), traffic=("客流", "人"),
                      avg_ticket=("客单价", "元"), conversion_rate=("成交转化率", "%"),
                      waste_rate=("损耗率", "%"), table_turnover=("翻台率", "次"))
        period = p["date"] if p["start_date"] == p["date"] else p["start_date"] + " 至 " + p["date"]
        rows = [f"**{p.get('store_id') or p['region'] + '区合计'} · {period}**"]
        for key in p["metrics"]:
            label, unit = labels[key]
            val = target[key]
            if type(val) not in (int, float) or not math.isfinite(val):
                return fail("指标缺失，暂无法给出准确结果。")
            fmt = ",.0f" if key in ("orders", "traffic") else ",.2f"
            rows.append(f"- {label} **{format(val, fmt)} {unit}**")
        rows.append("\n来源：FastAPI · SQLite 演示库")
        return dict(status="ok", answer="\n".join(rows),
                    store_id=store if p["start_date"] == p["date"] else "")
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return fail("返回数据格式异常，请核对 13B 的响应。")
