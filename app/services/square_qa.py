"""Read-only questions over a single authorized Square ledger."""
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from ..cache import cache
from .square_ledger import report
from .square_snapshot import timestamp
from .square_dify import classify, PLANS

RULES = [
    ("inventory", "库存|存货|还剩.*份|剩多少货", "当前库存"),
    ("pending_cents", "待退|待处理|退款中|没退|未退", "待处理退款"),
    ("net_cents", "净收|实收|扣.*退|退.*(之后|后|剩)|到手|净额", "净收款"),
    ("refunded_cents", "退款|退了|退掉|退回", "已完成退款"),
    ("paid_orders", "订单|成交|多少单|几单|开了.*单", "已支付订单"),
    ("sold", "销量|卖.*份|卖出|售出|销售数量|多少份", "售出"),
    ("payments", "支付.*(多少笔|几笔|次数)", "支付次数"),
    ("gross_cents", "收了|收款|收入|营业额|流水|销售额|多少钱|卖了多少", "收款总额"),
]
LABELS = {k: label for k, _, label in RULES}


def parse_day(q, today, last):
    days = [today - timedelta(days=n) for w, n in
            (("今天", 0), ("今日", 0), ("昨天", 1), ("昨日", 1), ("前天", 2)) if w in q]
    if re.search("最近有交易|最新交易|最近交易|最后交易", q):
        days.append(last)
    for y, m, d in re.findall(r"(?:(\d{4})[-年/])?(\d{1,2})[-月/](\d{1,2})日?", q):
        days.append(date(int(y or today.year), int(m), int(d)))
    if len(set(days)) > 1 or re.search("周|星期|上月|本月|这个月|近.*天|同比|环比|对比|明天|大前天|季度|去年", q):
        raise ValueError
    return days[0] if days else None


def answer(db, loc, question, context_key, now=None, use_dify=False):
    q = re.sub(r"\s+", "", question)
    data = report(db, loc)
    if not data:
        raise LookupError
    zone = data["timezone"]
    tz = timezone.utc if zone == "UTC" else ZoneInfo(zone)
    today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
    inv = data["current_inventory"] or {}
    through = timestamp(data["through"]).astimezone(tz)
    last = date.fromisoformat(max(data["daily"])) if data["daily"] else through.date()
    previous = cache.get_json(context_key) or {}
    meta = dict(source="Square Sandbox", location_id=loc, currency="USD", timezone=zone,
                provider="rule", fallback_reason=None,
                sales_updated_at=through.isoformat(), inventory_updated_at=inv.get("read_at"))

    def reply(text, hit=False, **details):
        return dict(meta, answer=text, hit=hit, **details)

    ids = re.findall(r"(?i)(?:L[A-Z0-9]{8,}|S\d{3,})", q)
    if (any(code.upper() != loc.upper() for code in ids)
            or re.search("其他|别家|别的|各店|全区|区域|排名|跨店|全公司|全国|哪家店|所有门店|全部门店", q)
            or "店" in re.sub("本店|本门店|这家店|当前门店|我们店|门店" + re.escape(loc), "", q)):
        return reply("仅支持当前授权门店。请在上方选择门店后查询。")
    if re.search("更新|同步时间|数据时间", q):
        stock_time = (f"{timestamp(inv['read_at']).astimezone(tz):%Y-%m-%d %H:%M:%S}" if inv.get("read_at") else "未知")
        return reply(f"交易同步至 {through:%Y-%m-%d %H:%M:%S}，库存读取时间 {stock_time}（{zone}）。",
                     True, metric="freshness")
    if re.search("利润|毛利|成本|客流|预测|排班|汇率|人民币|折合|换算|客单价|退款.*(几笔|多少笔)|哪款|单品|明细|每种|鸡|肉|饭|面|茶|豆|汤|蛋|时蔬|SO3-", q):
        return reply("目前支持美元收款、退款金额、净收款、订单数、总销量和库存合计。")
    try:
        explicit = parse_day(q, today, last)
    except ValueError:
        return reply("目前一次查询一个营业日，请指定有效日期，例如 2026-12-31。")
    metric = next((k for k, pattern, _ in RULES if re.search(pattern, q)), None)
    if not metric and explicit and re.fullmatch(r"(那|再看|换成|查|看看)?(今天|昨天|前天|今日|昨日|最近交易日|[\d年月日/-]+)(呢|的呢|怎么样)?[?？。]*", q):
        metric = previous.get("metric")
    if use_dify and (metric or re.search("钱|款|单子|多少单|多少份|进账|存量|货", q)):
        selected, reason = classify(q, previous.get("metric"), metric)
        if selected:
            metric = selected
            meta.update(provider="dify", plan=PLANS[selected][1])
        else:
            meta["fallback_reason"] = reason
    if metric not in LABELS:
        return reply("想查哪项？可以问“最近交易日收了多少钱”，再追问“扣除退款后呢”。")
    if metric == "inventory":
        if explicit and explicit != today:
            return reply("库存只保留最新同步余额，无法还原历史库存。")
        if not inv.get("balances") or not inv.get("read_at"):
            return reply("尚未同步库存，请先运行 Square 同步。")
        qty = sum(Decimal(v) for v in inv["balances"].values())
        value = format(qty.normalize(), "f")
        cache.set_json(context_key, {"metric": metric}, ttl=1800)
        return reply(f"最近同步的 {len(inv['balances'])} 款商品共剩 {value} 份。", True,
                     metric=metric, value=value, unit="份")
    day = explicit.isoformat() if explicit else previous.get("day") or last.isoformat()
    row = data["daily"].get(day)
    cache.set_json(context_key, dict(day=day, metric=metric), ttl=1800)
    if not row:
        hint = f"最近有交易的日期为 {last}。" if data["daily"] else ""
        return reply(f"{day} 没有已同步的支付记录，无法确认金额或数量。{hint}", business_date=day)
    value = row[metric]
    unit = "美分" if metric.endswith("_cents") else "份" if metric == "sold" else "笔"
    display = "USD $%d.%02d" % divmod(value, 100) if unit == "美分" else f"{value} {unit}"
    note = ""
    if metric in ("net_cents", "refunded_cents", "pending_cents"):
        note = " 退款按原支付日归集，处理中金额尚未扣除。"
    if metric == "paid_orders":
        note = " 包含支付成功后全额退款的订单。"
    if metric == "gross_cents":
        note = " 此金额未扣退款。"
    if meta["provider"] == "dify" and metric in {"gross_cents", "net_cents", "refunded_cents"}:
        note += (" 收款 $%.2f − 已退 $%.2f = 净收款 $%.2f。" %
                 (row["gross_cents"]/100, row["refunded_cents"]/100, row["net_cents"]/100))
    return reply(f"{day}（{zone}）{LABELS[metric]} {display}。{note}", True,
                 metric=metric, business_date=day, value=value, unit=unit)
