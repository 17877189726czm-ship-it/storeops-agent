"""由 scripts/build_dify_multi.py 生成，复制全文至 11B。"""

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




"""Dify 离线单店诊断。金额、客流和前四个同星期几的均值均为虚构。"""
import json
import re


def diagnose(params: str) -> dict:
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


"""独立 Dify Python 节点。模拟 28 天客流与订单，不读取真实员工数据。"""
import json
import math
from datetime import date, timedelta


def schedule(params: str) -> dict:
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


"""Dify 07B 排班结果解析。"""
import json


def parse_schedule(status_code: int, body: str) -> dict:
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


def inventory(params: str) -> dict:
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


"""Dify Python3 节点，输出可直接展示的库存证据。"""
import json
import math


def parse_inventory(status_code: int, body: str) -> dict:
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


def main(status, message, plan):
    def fail(msg):
        return dict(status="stop", message=msg, answer="", store_id="")

    if status != "ok":
        return fail(message or "未获得有效任务计划。")
    try:
        p = json.loads(plan)
        tasks = p["tasks"]
        store = p["store_id"]
        sections = []
        if "metric_rank" in tasks:
            if (p["role"] != "ops" or p["scope_type"] not in ("region", "group")
                    or p.get("permission_conflict") is not False
                    or (p["scope_type"] == "region" and p["scope_value"].strip() not in ("华东", "华东区"))
                    or (p["scope_type"] == "group" and p.get("region") not in ("华东", "华东区"))):
                return fail("无法执行区域排名。")
            rows = []
            for code, (base, now) in STORES.items():
                old, new = base[1] * base[2], now[1] * now[2]
                if old > 0 and new < old:
                    rows.append(((old-new)/old, code, old, new))
            if not rows:
                return fail("没有营业额下降的门店，未执行后续任务。")
            drop, store, old, new = max(rows)
            if sum(r[0] == drop for r in rows) > 1:
                return fail("多店降幅并列，请指定门店再执行后续任务。")
            sections.append(f"### 营业额降幅排名\n\n{CUTOFF} 华东区 {len(STORES)} 家模拟门店中，"
                            f"**{store}** 较前四个同星期几均值下降 **{drop:.1%}**"
                            f"（{old:,} 元 → {new:,} 元），降幅最大。")
        for task in tasks:
            if task == "metric_rank":
                continue
            item = dict(p, intent=task, tasks=[task], store_id=store)
            raw = json.dumps(item, ensure_ascii=False)
            if task == "diagnose":
                response = diagnose(raw)
                body = json.loads(response["body"])
                if response["status_code"] != 200:
                    return fail(body["detail"])
                sections.append("### 异常诊断\n\n" + body["data"]["answer_md"])
            elif task in ("schedule", "inventory"):
                run, parse, title = ((schedule, parse_schedule, "排班建议") if task == "schedule"
                                     else (inventory, parse_inventory, "备货建议"))
                out = parse(**run(raw))
                if out["status"] != "ok":
                    return fail(out["message"])
                sections.append("### " + title + "\n\n" + out["answer"])
            else:
                return fail("暂不支持该任务组合。")
        if not sections:
            return fail("任务列表为空。")
        return dict(status="ok", answer="\n\n".join(sections), store_id=store, message="")
    except (ValueError, KeyError, AttributeError, TypeError, OverflowError):
        return fail("任务计划或子任务返回异常，请检查 11A 输出。")
