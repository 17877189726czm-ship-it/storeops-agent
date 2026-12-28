"""Dify 09A 单店/区域日报和周报。仅用于固定样例演示。"""
import json
from datetime import date, timedelta


CUTOFF = date(2026, 12, 17)
# 06A 同口径，元组为客流、订单、单均金额。第五店补足 05C 区域合计。
STORES = {
    "S0001": ((250, 125, 50), (200, 100, 50)),
    "S0007": ((200, 100, 50), (200, 100, 40)),
    "S0013": ((200, 100, 50), (150, 75, 40)),
    "S0019": ((100, 50, 50), (100, 50, 50)),
    "S0025": ((60, 30, 50), (60, 30, 50)),
}


def daily(store, day):
    offset = (CUTOFF - day).days
    if offset == 0 or offset % 7 == 0:
        traffic, orders, price = STORES[store][int(offset == 0)]
        return orders * price, orders, traffic
    # 最近六天加截止日对应 05C 的 10000 至 16000 元趋势。
    orders = (320 - 20 * offset if offset < 7 else 300) // 5
    return orders * 50, orders, orders * 2


def aggregate(stores, days, divisor=1):
    rows = [daily(s, d) for s in stores for d in days]
    revenue, orders, traffic = [sum(col) / divisor for col in zip(*rows)]
    return dict(revenue=revenue, orders=orders, traffic=traffic,
                ticket=revenue / orders if orders else None,
                conversion=100 * orders / traffic if traffic else None)


def change(now, base):
    return (now / base - 1) * 100 if base and now is not None else None


def main(params: str) -> dict:
    def reply(code, value):
        obj = {"success": code == 200, "data" if code == 200 else "detail": value}
        return {"status_code": code, "body": json.dumps(obj, ensure_ascii=False)}

    try:
        p = json.loads(params)
        if not isinstance(p, dict) or p.get("intent") != "review":
            return reply(422, "请绑定 02.params，并确认意图为 review。")
        start, end = (date.fromisoformat(p[k]) for k in ("date_start", "date_end"))
    except (TypeError, KeyError, ValueError):
        return reply(422, "复盘参数或日期格式异常。")
    scope = p.get("scope_type")
    value = str(p.get("scope_value") or "").strip().upper()
    store = str(p.get("store_id") or "").strip().upper()
    if (p.get("permission_conflict") is not False or p.get("role") not in ("ops", "manager")
            or (p["role"] == "manager" and scope != "store")
            or scope not in ("store", "region", "group")
            or (scope == "store" and (not store or store != value))
            or (scope == "region" and value not in ("华东", "华东区"))
            or p.get("region") not in (None, "", "华东", "华东区")):
        return reply(403, "超出演示授权范围。")
    if scope == "group" and not store and not p.get("region"):
        return reply(422, "当前仅支持华东区或指定门店的模拟复盘。")
    if (store and store not in STORES) or p.get("city") or p.get("store_name"):
        return reply(422, "请使用华东区或模拟门店编号查询。")
    n = (end - start).days + 1
    if n not in (1, 7) or p.get("period_type") != ("daily" if n == 1 else "weekly"):
        return reply(422, "请更新 02 节点，复盘仅支持单日或连续七天。")
    if start < date(2026, 12, 1) or end > CUTOFF:
        return reply(422, "模拟复盘支持 2026-12-01 至 2026-12-17，较早数据仅供基线计算。")
    stores = [store] if store else list(STORES)
    days = [start + timedelta(days=i) for i in range(n)]
    baseline = ([start - timedelta(weeks=i) for i in range(1, 5)] if n == 1
                else [d - timedelta(days=7) for d in days])
    divisor = 4 if n == 1 else 1
    flags = []
    for sid in stores:
        now = aggregate([sid], days)
        base = aggregate([sid], baseline, divisor)
        dr, df, dt = [change(now[k], base[k]) for k in ("revenue", "traffic", "ticket")]
        if None in (dr, df, dt):
            continue
        dr, df, dt = [round(v, 6) for v in (dr, df, dt)]
        if dr <= -15 and df <= -8 and dt <= -8:
            label = "量价齐跌型"
        elif dr <= -15 and df <= -10 and abs(dt) <= 5:
            label = "客流下滑型"
        elif dr <= -10 and dt <= -8 and abs(df) <= 5:
            label = "客单价下滑型"
        else:
            continue
        flags.append(dict(store=sid, label=label, delta=dr))
    return reply(200, dict(scope=store or "华东区", count=len(stores), period=p["period_type"],
                           start=str(start), end=str(end), baseline=list(map(str, baseline)),
                           current=aggregate(stores, days), previous=aggregate(stores, baseline, divisor),
                           flags=sorted(flags, key=lambda row: row["delta"])))
