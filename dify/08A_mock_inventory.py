"""Dify Python3 单店库存快照和备货模拟。仅返回建议，不发起采购。"""
import json
from datetime import date
from decimal import Decimal as D, ROUND_CEILING


# 品名、单位、单均用量、目标天数、保质期、采购步长、历史日均用量基数
ITEMS = [
    ("鲜牛肉", "kg", "0.030", "1.5", 2, "0.5", "6"),
    ("鸡腿肉", "kg", "0.045", "1.5", 2, "0.5", "9"),
    ("大米", "kg", "0.090", "5", 30, "1", "18"),
    ("生菜", "kg", "0.035", "1.5", 2, "0.5", "7"),
    ("食用油", "L", "0.030", "6", 60, "1", "6"),
    ("面粉", "kg", "0.020", "5", 20, "1", "4"),
    ("包装餐盒", "个", "1.10", "5", 180, "10", "220"),
]
# 模拟客流基数和按 ITEMS 顺序排列的库存量
SAMPLES = {
    "S0001": (400, [3, 15, 130, 25, 55, 25, 120]),
    "S0007": (240, [9, 8, 70, 4, 33, 19, 910]),
    "S0013": (600, [5, 10, 72, 18, 45, 38, 330]),
    "S0019": (300, [8, 12, 100, 9, 45, 22, 1100]),
}


def forecast(base, target):
    # 与 07A 的四周模拟样本一致，非真实门店订单。
    week = [round(base * n / 100) for n in (90, 90, 95, 95, 105, 120, 105)]
    holiday = 1.2 if date(2027, 1, 1) <= target <= date(2027, 1, 3) else 1.0
    traffic = round(week[target.weekday()] * 1.1 * holiday)
    return round(traffic * (21 * round(base / 2) + 7 * round(base * 11 / 20)) / (4 * sum(week)))


def main(params: str) -> dict:
    def reply(code, value):
        obj = {"success": code == 200, "data" if code == 200 else "detail": value}
        return {"status_code": code, "body": json.dumps(obj, ensure_ascii=False)}

    try:
        p = json.loads(params)
    except (TypeError, ValueError):
        return reply(422, "无法解析输入，请绑定 02.params。")
    if not isinstance(p, dict) or p.get("intent") != "inventory" or p.get("inventory_mode") not in ("stock", "plan"):
        return reply(422, "请检查 02 节点版本和库存分支绑定。")
    store = str(p.get("store_id") or "").strip().upper()
    scope, role = p.get("scope_type"), p.get("role")
    value = str(p.get("scope_value") or "").strip().upper()
    if (p.get("permission_conflict") is not False or role not in ("manager", "ops")
            or scope not in ("store", "region", "group")
            or (role == "manager" and scope != "store")
            or (scope == "store" and (not value or value != store))
            or (scope == "region" and value not in ("华东", "华东区"))
            or p.get("region") not in ("华东", "华东区", "", None)):
        return reply(403, "超出演示范围。")
    if store not in SAMPLES or p.get("city") or p.get("store_name"):
        return reply(422, "请仅用演示门店编号 S0001、S0007、S0013 或 S0019。")
    cutoff = date(2026, 12, 17)
    if p.get("snapshot_date") != str(cutoff):
        return reply(422, "模拟库存快照固定为 2026-12-17，请核对 data_end。")
    base, quantities = SAMPLES[store]
    orders = None
    if p["inventory_mode"] == "plan":
        try:
            target = date.fromisoformat(p.get("target_date"))
        except (ValueError, TypeError):
            return reply(422, "请指定备货日期。")
        if not 1 <= (target - cutoff).days <= 21:
            return reply(422, "模拟备货支持 2026-12-18 至 2027-01-07。")
        orders = forecast(base, target)

    q = str(p.get("query", ""))
    aliases = {"鲜牛肉": "牛肉", "鸡腿肉": "鸡腿", "包装餐盒": "餐盒"}
    selected = [name for name, *_ in ITEMS if aliases.get(name, name) in q]
    risks = []
    if any(w in q for w in ("不足", "缺货", "短缺")):
        risks.append("缺货风险")
    if any(w in q for w in ("积压", "损耗风险")):
        risks.append("积压风险")
    rows = []
    for (name, unit, per, cover, life, step, avg), qty in zip(ITEMS, quantities):
        if selected and name not in selected:
            continue
        usage = D(per) * orders if orders else D(avg) * base / 400
        days = D(qty) / usage
        purchase = D(0)
        if days > life:
            risk = "积压风险"
        else:
            risk = "缺货风险" if days < D("0.8") else "正常"
            if orders and days < D(cover):
                if risk == "正常":
                    risk = "建议补货"
                units = (usage * D(cover) - qty) / D(step)
                purchase = units.to_integral_value(rounding=ROUND_CEILING) * D(step)
        if risks and risk not in risks:
            continue
        rows.append(dict(name=name, unit=unit, stock=qty, usage=float(usage),
                         days=float(round(days, 2)), shelf=life, cover=float(cover),
                         risk=risk, buy=float(purchase) if orders else None))
    return reply(200, dict(store=store, snapshot=str(cutoff), target=p.get("target_date"),
                           orders=orders, rows=rows, selected=selected, risks=risks))
