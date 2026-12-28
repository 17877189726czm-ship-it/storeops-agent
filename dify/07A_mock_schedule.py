"""独立 Dify Python 节点。模拟 28 天客流与订单，不读取真实员工数据。"""
import json
import math
from datetime import date, timedelta


def main(params: str) -> dict:
    def reply(code, value):
        body = {"success": code == 200, "data" if code == 200 else "detail": value}
        return {"status_code": code, "body": json.dumps(body, ensure_ascii=False)}

    try:
        p = json.loads(params)
        if not isinstance(p, dict) or p.get("intent") != "schedule":
            return reply(422, "请检查排班意图和参数绑定。")
        target = date.fromisoformat(p["target_date"])
    except (KeyError, TypeError, ValueError):
        return reply(422, "请指定有效排班日期。")

    store = str(p.get("store_id") or "").strip().upper()
    scope = p.get("scope_type")
    value = str(p.get("scope_value") or "").strip().upper()
    if (p.get("permission_conflict") or p.get("role") not in ("ops", "manager")
            or scope not in ("store", "region", "group")
            or (p["role"] == "manager" and scope != "store")
            or (scope == "store" and (not value or store != value))
            or (scope == "region" and value not in ("华东", "华东区"))
            or p.get("region") not in (None, "", "华东", "华东区")):
        return reply(403, "超出演示范围。")
    samples = {"S0001": (400, 10), "S0007": (240, 12),
               "S0013": (600, 11), "S0019": (300, 8)}
    if store not in samples or p.get("city") or p.get("store_name"):
        return reply(422, "请仅使用模拟门店编号 S0001、S0007、S0013 或 S0019。")
    cutoff = date(2026, 12, 17)
    if not 1 <= (target - cutoff).days <= 21:
        return reply(422, "模拟排班支持 2026-12-18 至 2027-01-07。")

    # 周一至周日的模拟客流分布。最近一周与前一周订单比为 1.10。
    base, quota = samples[store]
    history = []
    for i in range(28):
        day = cutoff - timedelta(days=27-i)
        flow = round(base * (90, 90, 95, 95, 105, 120, 105)[day.weekday()] / 100)
        orders = round(base * (11 if i >= 21 else 10) / 20)
        history.append((day, flow, orders))
    basis = [r for r in history if r[0].weekday() == target.weekday()]
    avg = sum(r[1] for r in basis) / len(basis)
    trend = sum(r[2] for r in history[-7:]) / sum(r[2] for r in history[-14:-7])
    trend = min(1.15, max(0.85, trend))
    holiday = 1.2 if date(2027, 1, 1) <= target <= date(2027, 1, 3) else 1.0
    traffic = round(avg * trend * holiday)
    orders = round(traffic * sum(r[2] for r in history) / sum(r[1] for r in history))
    # 沿用后端街边店时段分布与每人每小时 8.5 单的演示假设。
    shares = [6, 12, 16, 11, 5, 3, 4, 10, 13, 11, 6, 3]
    need = {h: max(2, math.ceil(orders * n / 850)) for h, n in enumerate(shares, 10)}
    early = max(need[10], need[14])
    late = max(need[h] for h in (15, 16, 20, 21))
    peak = max(0, max(need[h] for h in (11, 12, 13)) - early,
               max(need[h] for h in (17, 18, 19)) - late)
    a, b = int(quota * .40 + .5), int(quota * .45 + .5)
    shifts = [
        dict(name="早班", time="10:00–15:00", current=a, suggested=early),
        dict(name="晚班", time="15:00–22:00", current=b, suggested=late),
        dict(name="高峰支援", time="11:00–14:00、17:00–20:00", current=quota-a-b, suggested=peak),
    ]
    return reply(200, dict(store_id=store, biz_date=str(target), forecast_traffic=traffic,
                           forecast_orders=orders, shifts=shifts, trend_factor=trend,
                           holiday_factor=holiday, basis=[str(r[0]) for r in basis]))
