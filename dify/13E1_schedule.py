import json
import re
from datetime import date


def main(params, current_date, data_end):
    def stop(message):
        return dict(status="stop", message=message, request_body="")

    try:
        p = json.loads(params)
        if (p["intent"] != "schedule" or p["tasks"] != ["schedule"]
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return stop("请确认排班需求和门店权限。")
        store = p["store_id"].strip().upper()
        if not re.fullmatch(r"S[0-9]{4}", store) or p.get("city") or p.get("store_name"):
            return stop("请指定一家门店，例如给 S0145 生成明天的排班建议。")
        scope = p["scope_value"].strip().upper()
        local = p["scope_type"] == "store" and scope == store and p["role"] in ("manager", "ops")
        region = p["scope_type"] == "region" and scope in ("华东", "华东区") and p["role"] == "ops"
        if not (local or region) or p["region"] not in ("", "华东", "华东区"):
            return stop("仅支持授权范围内的华东门店。")
        today, cutoff = date.fromisoformat(current_date), date.fromisoformat(data_end)
        day = date.fromisoformat(p["target_date"])
        if cutoff > today or day < today or not 1 <= (day - cutoff).days <= 21:
            return stop("请指定不早于今天且在数据截止日后 21 天内的排班日期。")
        body = dict(store_id=store, target_date=str(day), data_end=str(cutoff), region="华东")
        return dict(status="ok", message="", request_body=json.dumps(body, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, AttributeError):
        return stop("请检查 02.params、当前日期、数据截止日及排班目标日期。")
