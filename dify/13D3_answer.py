import json


def main(status_code, body, request_body):
    def fail(text):
        return dict(status="error", answer=text, store_id="")
    if status_code in (401, 403):
        return fail("认证失败或门店超出授权范围。")
    if status_code != 200:
        return fail("暂时无法诊断，请检查接口、门店和数据日期。")
    try:
        p, res = json.loads(request_body), json.loads(body)
        if res["success"] is not True or res["data"]["hit"] is not True:
            return fail("没有可用的诊断结果。")
        f = res["data"]["facts"]
        store, day = p["store_id"], p["date"]
        if f["store_id"] != store or f["date"] != day:
            return fail("响应门店或日期与请求不一致。")
        t, b, c = f["target"], f["baseline"], f["changes"]
        lines = [f"**{store} · {f['store']} · {day} 经营诊断**",
                 f"营业额 **¥{t['revenue']:,.2f}**，订单 {t['orders']} 单，客流 {t['traffic']} 人，客单价 ¥{t['avg_ticket']:.2f}。"]
        if not b or not b.get("revenue") or not c:
            lines.append("缺少有效对比基线，暂不判断涨跌及原因。")
        else:
            lines.append(f"同星期营业额基线 ¥{b['revenue']:,.2f}，营业额 **{c['revenue_chg']:+.2f}%**，"
                         f"订单量 {c['orders_chg']:+.2f}%，客单价 {c['ticket_chg']:+.2f}%，客流 {c['traffic_chg']:+.2f}%。")
            if not isinstance(f["matched"], list):
                return fail("诊断规则结果格式异常。")
            for rule in f["matched"]:
                lines.append(f"规则提示 **{rule['rule']}**（{rule['severity']}），建议核查。{rule['suggestion']}")
            if not f["matched"]:
                lines.append("未命中异常规则，暂不能确定原因。建议核对分时段订单和到店转化情况。")
        lines.append("来源：FastAPI · SQLite 演示库")
        return dict(status="ok", answer="\n\n".join(lines), store_id=store)
    except (KeyError, ValueError, TypeError, AttributeError):
        return fail("诊断数据不完整，请检查接口输出和变量绑定。")
