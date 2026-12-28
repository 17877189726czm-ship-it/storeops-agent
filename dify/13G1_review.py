import json
import re
from datetime import date


def main(params, current_date, data_end):
    def stop(message):
        return dict(status="stop", message=message, request_body="")

    try:
        p = json.loads(params)
        if (p["intent"] != "review" or p["tasks"] != ["review"]
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return stop("请确认复盘需求和授权范围。")
        store = p["store_id"].strip().upper()
        if (store and not re.fullmatch("S[0-9]{4}", store)) or p.get("city") or p.get("store_name"):
            return stop("请使用单个门店编号或华东区生成复盘。")
        scope = p["scope_value"].strip().upper()
        local = p["scope_type"] == "store" and store and scope == store and p["role"] in ("manager", "ops")
        region = p["scope_type"] == "region" and scope in ("华东", "华东区") and p["role"] == "ops"
        if not (local or region) or p["region"] not in ("", "华东", "华东区"):
            return stop("仅支持授权门店或华东区域复盘。")
        if not store and re.search("这家|该店|那家|本店|单店", p["query"]):
            return stop("请指定复盘门店编号，例如 S0145。")
        start, end = date.fromisoformat(p["date_start"]), date.fromisoformat(p["date_end"])
        period = p["period_type"]
        if not end <= date.fromisoformat(data_end) <= date.fromisoformat(current_date):
            return stop("请核对复盘日期和数据截止日。")
        if (period not in ("daily", "weekly")
                or (end - start).days != {"daily": 0, "weekly": 6}[period]
                or ("周报" in p["query"] and period != "weekly")
                or ("日报" in p["query"] and period != "daily")):
            return stop("日报请选择一天，周报请选择连续七天。")
        body = dict(store_id=store, region="华东", data_end=data_end, period=period,
                    start_date=str(start), end_date=str(end))
        return dict(status="ok", message="", request_body=json.dumps(body, ensure_ascii=False))
    except (KeyError, ValueError, TypeError, AttributeError):
        return stop("请核对 02.params 的 period_type、日期和复盘范围。")
