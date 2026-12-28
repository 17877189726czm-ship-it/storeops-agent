import json
import re
from datetime import date


def main(params):
    def stop(text):
        return dict(status="stop", message=text, request_body="")
    try:
        p = json.loads(params)
        if (p["intent"] != "diagnose" or p["tasks"] != ["diagnose"]
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return stop("请核对诊断意图和授权范围。")
        store = p["store_id"].strip().upper()
        if not re.fullmatch("S[0-9]{4}", store) or p.get("city") or p.get("store_name"):
            return stop("请用单个门店编号查询，例如 S0145。")
        scope = p["scope_value"].strip().upper()
        local = p["scope_type"] == "store" and scope == store and p["role"] in ("manager", "ops")
        region = p["scope_type"] == "region" and scope in ("华东", "华东区") and p["role"] == "ops"
        if not (local or region) or p["region"] not in ("", "华东", "华东区"):
            return stop("仅支持授权范围内的华东门店。")
        day = date.fromisoformat(p["date_end"]).isoformat()
        if p["date_start"] not in ("", day) or p.get("target_date"):
            return stop("请指定一个历史营业日。")
        body = dict(store_id=store, date=day, region="华东")
        return dict(status="ok", message="", request_body=json.dumps(body, ensure_ascii=False))
    except (KeyError, ValueError, TypeError, AttributeError):
        return stop("请检查门店编号、诊断日期和 02.params。")
