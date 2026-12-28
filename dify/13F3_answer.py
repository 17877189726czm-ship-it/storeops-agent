import json
import math


def main(status_code, body, request_body):
    def fail(text):
        return dict(status="error", answer=text, store_id="")

    def num(value):
        if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
            raise ValueError()
        return f"{value:g}"

    if status_code in (401, 403):
        return fail("认证失败或门店超出授权范围。")
    if status_code != 200:
        return fail("库存请求失败，请核对数据截止日和备货日期。")
    try:
        req, res = json.loads(request_body), json.loads(body)
        if res["success"] is not True:
            return fail("未找到日期一致的库存快照，暂时无法提供建议。")
        d = res["data"]
        if (any(req[k] != d[k] for k in ("mode", "store_id", "data_end", "region"))
                or req.get("target_date") != d.get("target_date")):
            return fail("返回的门店、查询类型或日期与请求不一致。")
        rows = d["rows"]
        if not isinstance(rows, list):
            return fail("库存记录格式异常。")
        lines = [f"**{d['store_id']} {d['store_name']} · 库存快照 {d['data_end']}**"]
        table = []
        if d["mode"] == "stock":
            if rows:
                table = ["|品项|快照库存|可用天数|风险|", "|---|---:|---:|---|"]
                for r in rows:
                    if r["day"] != d["data_end"]:
                        return fail("库存快照日期不一致。")
                    days = num(r["days"]) if r["days"] is not None else "未知"
                    table.append(f"|{r['item']}|{r['stock']}|{days}|{r['risk']}|")
                lines.append("\n".join(table))
                lines.append("按历史日均消耗估算。低于 0.8 天提示缺货，超过保质期天数提示积压。")
            else:
                lines.append("本次筛选未发现符合条件的库存记录。")
        elif d["mode"] == "plan" and rows and d["target_date"]:
            lines.append(f"**{d['target_date']} 备货建议** · 预测订单 {num(d['forecast_orders'])} 单")
            table = ["|品项（单位）|快照库存|预计消耗|建议补货|提示|", "|---|---:|---:|---:|---|"]
            for r in rows:
                table.append(f"|{r['ingredient']}（{r['unit']}）|{num(r['stock_qty'])}|{num(r['forecast_usage'])}|"
                             f"{num(r['suggested_purchase'])}|{r['risk_label']}|")
            lines.append("\n".join(table))
            lines.append("按目标日消耗、目标覆盖天数和采购步长估算。未推算快照后到目标日前的库存变动，请核对在途采购和实际余量。")
        else:
            return fail("没有可用的备货记录。")
        lines.append("来源：SQLite 演示库 · 仅供参考，未下单。")
        return dict(status="ok", answer="\n\n".join(lines), store_id=d["store_id"])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return fail("库存结果不完整，请检查 13F 接口和变量绑定。")
