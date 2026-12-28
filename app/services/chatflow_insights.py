"""15D：仅汇总已登录店长在当前门店留下的云端回复。"""
import json
import re
from datetime import date, timedelta
from math import ceil
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select

from ..models import AdviceDecision, QaLog
from .export import MEDIA_CSV, attachment_response, csv_bytes

MISS_REASONS = ("日期错误", "门店范围错误", "指标理解错误", "数据结果不符", "服务异常", "其他")
REASON_COLUMNS = (*MISS_REASONS, "未填写")


def miss_reason(data):
    reason = data.get("miss_reason")
    return reason if reason in MISS_REASONS else "未填写"


FALLBACKS = {
    "经营服务暂时无法完成请求。请稍后带上门店或区域及日期重试。若持续失败，请联系管理员。",
    "暂时无法识别本次问题。请稍后重新输入完整的经营问题。",
    "暂时无法生成制度解答。请稍后重新提问，或向区域运营核对制度原文。",
    "知识检索服务暂不可用，请稍后重试。涉及审批时请核对制度原文。",
}


def can_assess(query, extra, advice):
    """覆盖问数未返回表格的情况，排除已识别的建议及制度、排班等请求。"""
    if advice:
        return False
    if extra.get("visual"):
        return True
    return bool(re.search("营业额|营收|销售额|订单量|订单数|客流|客单价|翻台率|损耗率|转化率", query)
                and not re.search("制度|规范|审批|定义|怎么算|口径|排班|备货|复盘|诊断", query))


def rate(n, total):
    return round(n * 100 / total, 1) if total else None


def counters():
    return dict(replies=0, fallbacks=0, hit=0, miss=0, up=0, down=0, adopt=0, decline=0, pending=0)


def finish(row):
    return dict(row, hit_pct=rate(row["hit"], row["hit"] + row["miss"]),
                positive_pct=rate(row["up"], row["up"] + row["down"]),
                adoption_pct=rate(row["adopt"], row["adopt"] + row["decline"]))


def reporting_window(account, days):
    if days not in (1, 7, 30):
        raise HTTPException(422, "仅支持今天、近 7 天或近 30 天")
    today = date.today()  # 与 QaLog.created_at 的服务器本地时间一致
    start = today - timedelta(days=days-1)
    filters = (QaLog.mode == "chatflow", QaLog.role == "manager",
               QaLog.session_id.startswith(account + ".", autoescape=True),
               QaLog.created_at >= start, QaLog.created_at < today + timedelta(days=1))
    return start, today, filters


def store_metadata(raw, store):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and data.get("scope_type") == "store" and data.get("scope_value") == store:
        return data


def retest_status(data):
    return data.get("retest") if data.get("retest") in ("passed", "failed") else "pending"


def missed_questions(db, account, store, days, reason=None, before=None, status=None):
    if reason is not None and reason not in REASON_COLUMNS:
        raise HTTPException(422, "请选择有效的未命中原因")
    _, _, filters = reporting_window(account, days)
    query = select(QaLog.id, QaLog.created_at, QaLog.parsed_json).where(*filters)
    if before is not None:
        query = query.where(QaLog.id < before)
    # 先核对授权范围和最新标记，再读取这一页的问题和摘要。
    matches = {}
    for log in db.execute(query.order_by(QaLog.id.desc()).execution_options(yield_per=100)):
        data = store_metadata(log.parsed_json, store)
        if not data or data.get("assessment") != "miss":
            continue
        label = miss_reason(data)
        if status and retest_status(data) != status:
            continue
        if reason is not None and label != reason:
            continue
        matches[log.id] = dict(log_id=log.id, retest=retest_status(data), retested_at=data.get("retested_at"),
                               time=log.created_at.strftime("%Y-%m-%d %H:%M:%S"), reason=label,
                               resolved_day=data.get("resolved_day"), date_source=data.get("date_source"))
        if len(matches) == 6:
            break
    ids = list(matches)[:5]
    items = []
    if ids:
        page = select(QaLog.id, QaLog.query, func.substr(QaLog.answer, 1, 241)).where(
            *filters, QaLog.id.in_(ids)).order_by(QaLog.id.desc())
        for log_id, question, answer in db.execute(page):
            items.append(dict(matches[log_id], query=question,
                              excerpt=answer[:240] + ("…" if len(answer) > 240 else "")))
    return dict(items=items, before=ids[-1] if len(matches) > 5 else None)


def retest_row(reason, counts):
    reviewed = counts["passed"] + counts["failed"]
    total = reviewed + counts["pending"]
    return dict(reason=reason, **counts, total=total, reviewed=reviewed,
                coverage_pct=rate(reviewed, total), pass_pct=rate(counts["passed"], reviewed))


def clean_usage(raw):
    """只保留可计量字段，缺报和零费用分别处理。"""
    if not isinstance(raw, dict):
        return {}
    result = {}
    tokens = raw.get("total_tokens")
    if type(tokens) is int and 0 <= tokens <= 10**9:
        result["total_tokens"] = tokens
    price, currency = raw.get("total_price"), raw.get("currency")
    if currency in ("USD", "CNY") and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,18})?", str(price)):
        result.update(total_price=str(price), currency=currency)
    return result


def summarize(db, account, store, days):
    start, today, filters = reporting_window(account, days)
    daily = {start + timedelta(days=i): dict(counters(), reasons=dict.fromkeys(REASON_COLUMNS, 0))
             for i in range(days)}
    kinds = {kind: dict(adopt=0, decline=0, pending=0) for kind in ("经营诊断", "排班建议", "备货建议")}
    latest = (select(func.max(AdviceDecision.id)).where(
        AdviceDecision.account_id == account, AdviceDecision.store_id == store,
        AdviceDecision.log_id == QaLog.id).correlate(QaLog).scalar_subquery())
    query = (select(QaLog.created_at, QaLog.parsed_json, QaLog.feedback, QaLog.latency_ms,
                    QaLog.answer.in_(FALLBACKS).label("fallback"), AdviceDecision.decision)
             .select_from(QaLog).outerjoin(AdviceDecision, AdviceDecision.id == latest)
             .where(*filters))
    times = []
    slowest = []
    token_samples = []
    costs = {}
    retests = dict(pending=0, passed=0, failed=0)
    by_reason = {reason: retests.copy() for reason in REASON_COLUMNS}
    for log in db.execute(query):
        data = store_metadata(log.parsed_json, store)
        if not data:
            continue
        row = daily[log.created_at.date()]
        row["replies"] += 1
        row["fallbacks"] += int(log.fallback)
        times.append(log.latency_ms)
        usage = clean_usage(data.get("usage"))
        # 仅保留当前账号及门店最慢的五条摘要，不返回对话正文或会话标识。
        slowest.append(dict(at=log.created_at.isoformat(sep=" ", timespec="seconds"),
                            ms=log.latency_ms, fallback=bool(log.fallback),
                            continued=data.get("continued") if type(data.get("continued")) is bool else None,
                            tokens=usage.get("total_tokens")))
        slowest.sort(key=lambda r: (r["ms"], r["at"]), reverse=True)
        del slowest[5:]
        if "total_tokens" in usage:
            token_samples.append(usage["total_tokens"])
        if "total_price" in usage:
            bucket = costs.setdefault(usage["currency"], {"samples":0, "amount":Decimal(0)})
            bucket["samples"] += 1
            bucket["amount"] += Decimal(usage["total_price"])
        if data.get("assessment") in ("hit", "miss"):
            row[data["assessment"]] += 1
            if data["assessment"] == "miss":
                reason, status = miss_reason(data), retest_status(data)
                row["reasons"][reason] += 1
                retests[status] += 1
                by_reason[reason][status] += 1
        if log.feedback in ("up", "down"):
            row[log.feedback] += 1
        advice = data.get("advice")
        if isinstance(advice, dict) and advice.get("kind") in kinds:
            status = log.decision if log.decision in ("adopt","decline") else "pending"
            kinds[advice["kind"]][status] += 1
            row[status] += 1
    total = finish({k: sum(r[k] for r in daily.values()) for k in counters()})
    total["reasons"] = {k: sum(r["reasons"][k] for r in daily.values()) for k in REASON_COLUMNS}
    times.sort()
    total["p50_ms"] = times[ceil(len(times)*.5)-1] if times else None
    total["token_samples"] = len(token_samples)
    total["tokens"] = sum(token_samples) if token_samples else None
    total["costs"] = {k:dict(samples=v["samples"], amount=format(v["amount"], "f"))
                      for k,v in costs.items()}
    total["p95_ms"] = times[ceil(len(times)*.95)-1] if times else None
    total["avg_ms"] = round(sum(times)/len(times)) if times else None
    breakdown = [retest_row(reason, counts) for reason, counts in by_reason.items() if any(counts.values())]
    breakdown.sort(key=lambda r: (-r["failed"], -r["pending"], -r["total"]))
    return dict(store=store, start=str(start), end=str(today), total=total, retests=retests,
                slowest=slowest,
                retest_rows=[retest_row("合计", retests), *breakdown],
                daily=[dict(day=str(d), **finish(row)) for d,row in daily.items()],
                kinds=[dict(kind=k, **v, adoption_pct=rate(v["adopt"], v["adopt"]+v["decline"]))
                       for k,v in kinds.items()])


def export_retests(data):
    rows = [["门店", "开始日期", "结束日期", "原因", "未命中", "待复测", "已复测",
             "复测通过", "仍未解决", "复测覆盖率(%)", "复测通过率(%)"]]
    for row in data["retest_rows"]:
        rows.append([data["store"], data["start"], data["end"], row["reason"], row["total"],
                     row["pending"], row["reviewed"], row["passed"], row["failed"],
                     row["coverage_pct"], row["pass_pct"]])
    response = attachment_response(csv_bytes(rows), media_type=MEDIA_CSV,
        filename=f"{data['store']}_复测效果_{data['start']}_{data['end']}.csv")
    response.headers["Cache-Control"] = "no-store"
    return response


def export_csv(data):
    keys = ["replies","fallbacks","hit","miss","hit_pct","up","down","positive_pct",
            "adopt","decline","pending","adoption_pct","avg_ms","p95_ms"]
    rows = [["门店","日期或建议类型","回复数","服务异常回复","命中","未命中","问数命中率(%)",
             "有帮助","不准确","好评率(%)","采纳","不采纳","待处理","采纳率(%)","平均耗时(ms)","P95(ms)",
             *("未命中·"+k for k in REASON_COLUMNS)]]
    for item in [dict(day="合计", **data["total"]), *data["daily"], *data["kinds"]]:
        rows.append([data["store"], item.get("day") or item["kind"], *(item.get(k) for k in keys),
                     *(item.get("reasons", {}).get(k) for k in REASON_COLUMNS)])
    response = attachment_response(csv_bytes(rows), media_type=MEDIA_CSV,
        filename=f"{data['store']}_智能体效果_{data['start']}_{data['end']}.csv")
    response.headers["Cache-Control"] = "no-store"
    return response
