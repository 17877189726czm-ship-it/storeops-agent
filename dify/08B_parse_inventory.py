"""Dify Python3 节点，输出可直接展示的库存证据。"""
import json
import math


def main(status_code: int, body: str) -> dict:
    def error(text):
        return dict(status="error", answer="", message=text)

    if status_code in (401, 403):
        return error("库存接口鉴权失败或门店超出授权范围。")
    if status_code not in (200, 422):
        return error("库存服务暂时不可用。")
    try:
        obj = json.loads(body)
        if status_code == 422:
            detail = obj.get("detail")
            return error(detail if isinstance(detail, str) else "请检查门店编号和日期。")
        data = obj["data"]
        if obj["success"] is not True or not isinstance(data["rows"], list):
            return error("未获得有效库存数据。")
        orders = data["orders"]
        if orders is not None and (type(orders) is not int or orders <= 0):
            return error("预测订单量异常。")
        lines = [f"【模拟数据】**{data['store']} · 库存快照 {data['snapshot']}**"]
        if orders:
            lines.append(f"备货日 {data['target']}，预测 **{orders} 单**。按当日需求估算覆盖天数，假设快照库存不变，未扣除期间消耗或在途采购。")
        else:
            lines.append("按历史日均消耗估算可用天数。")
        if not data["selected"]:
            lines.append("查询范围为全部 7 个模拟品项，未指定或未识别具体品名。")
        if data["risks"]:
            lines.append("筛选条件：" + "、".join(data["risks"]))
        if not data["rows"]:
            lines.append("在上述范围内未找到符合条件的库存记录。")
        else:
            cols = ["品项", "现存", "预测日耗" if orders else "历史日耗", "可用天数", "保质期（天）", "判断"]
            if orders:
                cols += ["目标天数", "建议采购"]
            table = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            for r in data["rows"]:
                fields = ["stock", "usage", "days", "shelf"] + (["cover", "buy"] if orders else [])
                if any(type(r[k]) not in (int, float) or not math.isfinite(r[k]) or r[k] < 0 for k in fields):
                    return error("库存或采购数据异常，请核实。")
                unit = r["unit"]
                cells = [r["name"], f"{r['stock']:g}{unit}", f"{r['usage']:g}{unit}",
                         f"{r['days']:.2f}", str(r["shelf"]), r["risk"]]
                if orders:
                    cells += [f"{r['cover']:g}", f"{r['buy']:g}{unit}"]
                table.append("| " + " | ".join(cells) + " |")
            lines.append("\n".join(table))
            lines.append("可用天数低于 0.8 天提示缺货风险。超过标称保质期提示积压风险，不能据此判断具体批次是否过期。")
        return dict(status="ok", answer="\n\n".join(lines), message="")
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return error("库存响应格式异常，请检查上游节点。")
