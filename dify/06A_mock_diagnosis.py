"""Dify 离线单店诊断。金额、客流和前四个同星期几的均值均为虚构。"""
import json
import re


def main(params: str) -> dict:
    def reply(code, text):
        payload = ({"success": True, "data": {"answer_md": text}}
                   if code == 200 else {"success": False, "detail": text})
        return {"status_code": code, "body": json.dumps(payload, ensure_ascii=False)}

    try:
        p = json.loads(params)
    except (TypeError, ValueError):
        return reply(422, "无法解析诊断请求。")
    if not isinstance(p, dict) or p.get("intent") != "diagnose":
        return reply(422, "请检查诊断分支的输入。")

    # 仅用于模拟范围检查，真实权限由 FastAPI 确认。
    scope = p.get("scope_type")
    value = str(p.get("scope_value") or "").strip().upper()
    store = str(p.get("store_id") or "").strip().upper()
    east = ("华东", "华东区")
    if (p.get("permission_conflict") or scope not in ("group", "region", "store")
            or p.get("role") not in ("ops", "manager")
            or (p.get("role") == "manager" and scope != "store")
            or (scope == "region" and value not in east)
            or (p.get("region") and p["region"] not in east)):
        return reply(403, "超出演示范围。")
    if scope == "store":
        if not value or (store and store != value):
            return reply(403, "门店范围不匹配。")
        store = value
    ids = set(re.findall(r"S[0-9]{4,}", str(p.get("query", "")).upper()))
    if not store or (ids and ids != {store}):
        return reply(422, "请指定一家门店，例如「诊断 S0001 昨天的营业额异常」。")
    if p.get("city") or p.get("store_name"):
        return reply(422, "离线样例仅按门店编号匹配，请去掉城市和门店名称。")
    if p.get("date_start") != "2026-12-17" or p.get("date_end") != "2026-12-17":
        return reply(422, "离线诊断仅提供 2026-12-17 的单日样例。")
    if not isinstance(p.get("metrics", []), list) or any(
        m not in ("revenue", "traffic", "avg_ticket") for m in p.get("metrics", [])
    ):
        return reply(422, "离线样例仅支持营业额、客流和客单价分析。")

    # (客流, 成交订单, 客单价)，每行依次是基线和当天。
    samples = {
        "S0001": ((250, 125, 50), (200, 100, 50)),
        "S0007": ((200, 100, 50), (200, 100, 40)),
        "S0013": ((200, 100, 50), (150, 75, 40)),
        "S0019": ((100, 50, 50), (100, 50, 50)),
    }
    if store not in samples:
        return reply(422, "该编号没有离线诊断样例，请选择 S0001、S0007、S0013 或 S0019。")
    (f0, n0, t0), (f, n, t) = samples[store]
    r0, r = n0 * t0, n * t
    dr, df, dt = [(now - old) * 100 / old for old, now in ((r0, r), (f0, f), (t0, t))]
    if dr <= -15 and df <= -8 and dt <= -8:
        label, action = "量价齐跌型", "分时段核对进店人数，同时检查套餐销量和实际折扣。"
    elif dr <= -15 and df <= -10 and abs(dt) <= 5:
        label, action = "客流下滑型", "对比午晚高峰进店人数，核对营业时长和客流计数是否异常。"
    elif dr <= -10 and dt <= -8 and abs(df) <= 5:
        label, action = "客单价下滑型", "检查高价套餐占比、加购率和优惠券使用情况。"
    else:
        label, action = "未命中三类下滑规则", "继续观察，不根据单日波动调整经营策略。"
    lines = [
        f"【模拟数据】**{store} · 2026-12-17 · {label}**",
        "对比基线为前四个同星期几的模拟均值。",
        "| 指标 | 基线 | 当日 | 变化 |\n|---|---:|---:|---:|\n"
        f"| 营业额（元） | {r0:,} | {r:,} | {dr:+.1f}% |\n"
        f"| 客流（人） | {f0} | {f} | {df:+.1f}% |\n"
        f"| 客单价（元） | {t0} | {t} | {dt:+.1f}% |",
        f"订单量从 {n0} 单到 {n} 单，转化率均为 50%。",
        f"**建议核查**　{action}",
    ]
    return reply(200, "\n\n".join(lines))
