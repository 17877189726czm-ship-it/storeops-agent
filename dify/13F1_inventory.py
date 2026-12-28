import json
import re
from datetime import date


def main(params, current_date, data_end):
    def stop(message):
        return dict(status="stop", message=message, request_body="")
    try:
        p = json.loads(params)
        if (p["intent"] != "inventory" or p["tasks"] != ["inventory"]
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return stop("请确认库存查询或备货需求及门店权限。")
        store = p["store_id"].strip().upper()
        if not re.fullmatch(r"S[0-9]{4}", store) or p.get("city") or p.get("store_name"):
            return stop("请用一家门店的编号查询，例如 S0145。")
        scope = p["scope_value"].strip().upper()
        local = p["scope_type"] == "store" and scope == store and p["role"] in ("manager", "ops")
        region = p["scope_type"] == "region" and scope in ("华东", "华东区") and p["role"] == "ops"
        if not (local or region) or p["region"] not in ("", "华东", "华东区"):
            return stop("仅支持授权范围内的华东门店。")
        today, cutoff = date.fromisoformat(current_date), date.fromisoformat(data_end)
        mode = p["inventory_mode"]
        if cutoff > today or p["snapshot_date"] != data_end or mode not in ("stock", "plan"):
            return stop("请核对库存快照日期及查询类型。")
        if not isinstance(p["query"], str) or len(p["query"]) > 300:
            return stop("请用 300 字以内的问题描述库存或备货需求。")
        body = dict(store_id=store, region="华东", data_end=data_end, mode=mode, query=p["query"])
        if mode == "plan":
            target = date.fromisoformat(p["target_date"])
            if target < today or not 1 <= (target - cutoff).days <= 21:
                return stop("请选择不早于今天且在数据截止日后 21 天内的备货日期。")
            body["target_date"] = str(target)
        elif p.get("target_date"):
            return stop("库存仅支持最新快照。")
        return dict(status="ok", message="", request_body=json.dumps(body, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, AttributeError):
        return stop("请核对 02.params 中的 inventory_mode、snapshot_date、门店和日期。")
