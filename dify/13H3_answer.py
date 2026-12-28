import json
import re


def main(status_code, body, request_body, params):
    def fail(text):
        return dict(status="error", answer=text, store_id="", next_memory="")

    if status_code in (401, 403):
        return fail("认证失败或超出授权范围。")
    if status_code != 200:
        return fail("组合查询失败，请检查接口和日期。")
    try:
        req, res, p = map(json.loads, (request_body, body, params))
        if res.get("code") == "tie":
            return fail("最大降幅有并列，未自动选择门店。请指定一家门店再分析。")
        if res.get("code") == "no_decline":
            return fail("没有找到可确认下滑的门店，请改用门店编号或其他营业日。")
        data = res["data"]
        steps, errors, store = data["steps"], data["errors"], data["store_id"]
        if (data["plan"] != req or set(req["tasks"]) != set(p["tasks"])
                or set(steps) | set(errors) != set(req["tasks"]) or set(steps) & set(errors)
                or not re.fullmatch(r"S[0-9]{4}", store) or (req["store_id"] and store != req["store_id"])
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return fail("响应与计划不一致，已停止写入记忆。")
        scope = [p["role"], p["scope_type"], p["scope_value"].strip().upper()]
        if not ((scope[:2] == ["ops", "region"] and scope[2] in ("华东", "华东区"))
                or (scope[0] in ("manager", "ops") and scope[1:] == ["store", store] and req["store_id"] == store)):
            return fail("请核对门店权限。")
        history, target = req["history"], req["target_date"]
        lines = [f"## {store} · 综合经营分析"]
        if "metric_rank" in steps:
            r = steps["metric_rank"]
            lines.append(f"**{history} 华东区营业额降幅第一** · {r['store']}，营业额 ¥{r['revenue']:,.2f}，较同星期基线 {r['change']:+.2f}%。")
        if "diagnose" in steps:
            f = steps["diagnose"]
            if f["store_id"] != store or f["date"] != history:
                return fail("诊断门店或日期与计划不一致。")
            c = f["changes"]
            lines.append(f"### {history} 经营诊断 · {f['store']}")
            if c and all(c.get(k) is not None for k in ("orders_chg", "traffic_chg", "ticket_chg", "revenue_chg")):
                lines.append(f"营业额 {c['revenue_chg']:+.2f}%，订单量 {c['orders_chg']:+.2f}%，客流 {c['traffic_chg']:+.2f}%，客单价 {c['ticket_chg']:+.2f}%。")
            else:
                lines.append("对比基线不足。")
            for r in f["matched"]:
                lines.append(f"- {r['rule']}（{r['severity']}）· {r['suggestion']}")
            if not f["matched"]:
                lines.append("未命中异常规则，暂不能确定原因。建议核查分时订单和转化情况。")
        forecasts = {steps[t]["forecast_orders"] for t in ("schedule", "inventory") if t in steps}
        if len(forecasts) > 1:
            return fail("排班与备货预测不一致，暂不提供计划。")
        if forecasts:
            lines.append(f"### {target} 计划 · 预计 {forecasts.pop()} 单")
        if "schedule" in steps:
            a = steps["schedule"]
            lines.append(f"**排班建议** · 高峰同时在岗 {a['max_suggested']} 人")
            lines.append("\n".join(f"- {s['name']}（{s['time']}）建议 {s['suggested']} 人" for s in a["shifts"]))
        if "inventory" in steps:
            rows = ["|食材|快照库存|建议补货|提示|", "|---|---:|---:|---|"]
            for i in steps["inventory"]["purchase"]:
                rows.append(f"|{i['ingredient']}|{i['stock_qty']:g}{i['unit']}|{i['suggested_purchase']:g}{i['unit']}|{i['risk_label']}|")
            lines.extend([f"**备货建议** · 快照 {req['data_end']}", "\n".join(rows),
                          "未推算快照之后的库存变动，请核对实际余量和在途采购。"])
        labels = dict(diagnose="诊断", schedule="排班", inventory="备货")
        for task, msg in errors.items():
            lines.append(f"未完成{labels[task]}：{msg}。")
        lines.append("SQLite 演示库 · 仅供参考，未提交排班或采购。")
        text = "\n\n".join(lines)
        if not steps or res["success"] is not True:
            return fail(text)
        state = dict(source="db", scope=scope, store=store, history=history or "",
                     target=target or "", day=req["current_date"], cutoff=req["data_end"])
        return dict(status="partial" if errors else "ok", answer=text, store_id="" if errors else store,
                    next_memory="" if errors else json.dumps(state, ensure_ascii=False))
    except (KeyError, TypeError, ValueError, AttributeError):
        return fail("请检查 13H 的返回数据和变量绑定。")
