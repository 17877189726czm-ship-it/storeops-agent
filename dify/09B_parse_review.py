"""Dify 09B 生成可核对的复盘数据表。"""
import json
import math


def main(status_code: int, body: str) -> dict:
    def error(msg):
        return dict(status="error", answer="", message=msg)

    if status_code in (401, 403):
        return error("请检查接口授权与复盘范围。")
    if status_code not in (200, 422):
        return error("复盘服务暂时不可用。")
    try:
        obj = json.loads(body)
        if status_code == 422:
            detail = obj.get("detail")
            return error(detail if isinstance(detail, str) else "请核对复盘参数。")
        d = obj["data"]
        if obj["success"] is not True or d["period"] not in ("daily", "weekly"):
            return error("复盘响应无效。")
        daily = d["period"] == "daily"
        dates = d["baseline"]
        if len(dates) != (4 if daily else 7):
            return error("缺少完整的对比周期。")
        title = "日报" if daily else "周报"
        period = d["end"] if daily else f"{d['start']} 至 {d['end']}"
        ref = ("前四个同星期营业日均值，" + "、".join(dates) if daily
               else f"前七天，{dates[0]} 至 {dates[-1]}")
        lines = [f"【模拟数据】**{d['scope']}经营{title} · {period}**",
                 f"覆盖 {d['count']} 家门店。对比基准为{ref}。"]
        table = ["| 指标 | 本期 | 基准 | 变化 |", "|---|---:|---:|---:|"]
        for k, label in (("revenue","营业额（元）"), ("orders","订单量（单）"),
                         ("traffic","客流（人）"), ("ticket","客单价（元）"), ("conversion","转化率")):
            a, b = d["current"][k], d["previous"][k]
            if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in (a,b)):
                return error("经营指标缺失或格式异常。")
            if k == "conversion":
                delta = f"{a-b:+.2f} 个百分点"
                left, right = f"{a:.2f}%", f"{b:.2f}%"
            else:
                delta = f"{(a/b-1)*100:+.2f}%" if b else "基准为零，不计算变化率"
                left, right = f"{a:,.2f}", f"{b:,.2f}"
            table.append(f"| {label} | {left} | {right} | {delta} |")
        lines.append("\n".join(table))
        flags = d["flags"]
        if not isinstance(flags, list):
            return error("异常列表格式错误。")
        lines.append(f"本期按周期合计值判断，命中下滑规则的门店共 **{len(flags)} 家**。")
        if flags:
            lines.append("\n".join(f"- {r['store']} · {r['label']} · 营业额 {r['delta']:+.1f}%" for r in flags))
        return dict(status="ok", answer="\n\n".join(lines), message="")
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return error("复盘响应格式异常，请检查 09A。")
