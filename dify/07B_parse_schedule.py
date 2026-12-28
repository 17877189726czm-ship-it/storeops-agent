"""Dify 07B 排班结果解析。"""
import json


def main(status_code: int, body: str) -> dict:
    def error(message):
        return {"status": "error", "answer": "", "message": message}

    if status_code in (401, 403):
        return error("无法访问该门店，请核对授权范围。")
    if status_code not in (200, 422):
        return error("排班服务暂时不可用。")
    try:
        result = json.loads(body)
        if status_code == 422:
            detail = result.get("detail")
            return error(detail if isinstance(detail, str) else "请检查排班参数。")
        data = result["data"]
        shifts = data["shifts"]
        if result["success"] is not True or len(shifts) != 3:
            return error("缺少完整的班次数据。")
        lines = [
            f"【模拟排班】**{data['store_id']} · {data['biz_date']}**",
            f"预测客流 **{data['forecast_traffic']} 人**，预计 **{data['forecast_orders']} 单**。",
            "参考日期：" + "、".join(data["basis"]),
            f"订单趋势系数 {data['trend_factor']:.2f}，节假日系数 {data['holiday_factor']:.2f}。",
            "| 班次 | 时段 | 模拟配置 | 建议人数 | 调整人数 |\n|---|---|---:|---:|---:|",
        ]
        for s in shifts:
            a, b = s["current"], s["suggested"]
            if any(type(n) is not int or n < 0 for n in (a, b)):
                return error("班次人数异常，请核对数据。")
            lines[-1] += f"\n| {s['name']} | {s['time']} | {a} | {b} | {b-a:+d} |"
        lines.append("正数表示建议增派，负数表示可评估调配。高峰支援叠加在基础班次上，须由店长核对实际到岗与岗位能力。")
        return {"status": "ok", "answer": "\n\n".join(lines), "message": ""}
    except (ValueError, KeyError, TypeError, AttributeError):
        return error("排班数据格式异常，请检查上游节点。")
