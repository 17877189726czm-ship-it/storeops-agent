import json
import re
from datetime import date, timedelta


def main(params, current_date, data_end):
    def stop(text):
        return dict(status="stop", message=text, request_body="")

    try:
        p = json.loads(params)
        tasks = p["tasks"]
        order = ("metric_rank", "diagnose", "schedule", "inventory")
        if (p["intent"] != "multi_task" or not isinstance(tasks, list) or len(tasks) < 2
                or len(set(tasks)) != len(tasks) or not set(tasks) <= set(order)):
            return stop("请选择降幅排名、单店诊断、排班和备货中的至少两项，其他业务请单独提问。")
        tasks = [t for t in order if t in tasks]
        store = p["store_id"].strip().upper()
        scope = p["scope_value"].strip().upper()
        local = p["scope_type"] == "store" and p["role"] in ("manager", "ops") and store == scope
        region = p["scope_type"] == "region" and p["role"] == "ops" and scope in ("华东", "华东区")
        if (p["permission_conflict"] is not False or p["need_clarification"] is not False
                or not (local or region) or p["region"] not in ("", "华东", "华东区")):
            return stop("请核对授权门店和区域。")
        if p.get("city") or p.get("store_name"):
            return stop("请使用单店编号或华东区整体排名。")
        cond = p.get("condition") or {}
        if "metric_rank" in tasks:
            if (not region or store or p["metrics"] != ["revenue"] or p["dimension"] != "store"
                    or (p["rank_by"], p["sort"], p["limit"]) != ("change", "asc", 1)
                    or cond.get("operator") or cond.get("value") is not None):
                return stop("排名仅支持华东区单日营业额降幅最大的一家门店。")
        elif not re.fullmatch("S[0-9]{4}", store):
            return stop("请指定一家门店，例如 S0145。")
        q = p["query"]
        if "inventory" in tasks and not re.search("备货|补货|采购|进货|订货", q):
            return stop("组合任务仅支持备货计划，库存明细请单独查询。")
        today, cutoff = date.fromisoformat(current_date), date.fromisoformat(data_end)
        if cutoff > today:
            return stop("请核对数据截止日。")
        history = target = None
        if "metric_rank" in tasks or "diagnose" in tasks:
            start, end = p["date_start"], p["date_end"]
            if (start and end and start != end) or re.search("上周|本周|近[七7]天|上月", q):
                return stop("排名和诊断需要同一个历史营业日。")
            day = date.fromisoformat(end or start)
            if (day > cutoff or ("昨天" in q and day != today - timedelta(days=1))
                    or ("前天" in q and day != today - timedelta(days=2))):
                return stop("历史营业日与提问不一致或超过数据截止日。")
            history = str(day)
        if "schedule" in tasks or "inventory" in tasks:
            offsets = {n for w, n in (("今天", 0), ("今日", 0), ("明天", 1), ("明日", 1), ("后天", 2)) if w in q}
            if len(offsets) > 1:
                return stop("请给排班和备货指定同一个计划日。")
            plan = today + timedelta(days=offsets.pop()) if offsets else date.fromisoformat(p["target_date"])
            if plan < today or not 1 <= (plan - cutoff).days <= 21:
                return stop("计划日不能早于今天，且须在截止日之后 21 天内。")
            target = str(plan)
        explicit = set(re.findall(r"\d{4}-\d{2}-\d{2}", q))
        if explicit - {history, target}:
            return stop("提问中的日期与任务日期不一致，请确认营业日和计划日。")
        body = dict(region="华东", store_id=store, tasks=tasks, current_date=str(today),
                    data_end=str(cutoff), history=history, target_date=target)
        return dict(status="ok", message="", request_body=json.dumps(body, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return stop("请核对 02.params、历史营业日和排班备货日期。")
