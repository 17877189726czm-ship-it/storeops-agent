"""每个业务分支成功后运行。只保存本轮有依据的字段。"""
import json
import re
from datetime import date


def main(params, current_date, data_end, resolved_store="", status="ok"):
    empty = {"next_memory": ""}
    try:
        p = json.loads(params)
        if status != "ok" or p["permission_conflict"] is not False:
            return empty
        scope = [p["role"], p["scope_type"], p["scope_value"].strip().upper()]
        tasks = p["tasks"]
        if p["intent"] not in ("metric_rank", "multi_task", "diagnose", "schedule", "inventory", "review"):
            return empty
        # 复盘只继承明确的单店，不从区域报告中提取异常门店，也不沿用报告日期备货。
        if p["intent"] == "review" and (tasks != ["review"] or not p.get("store_id")):
            return empty
        # 12A 的“为什么下降”会生成单日营业额诊断，只记住语义一致的唯一排名结果。
        if p["intent"] == "metric_rank":
            if (tasks != ["metric_rank"] or p.get("dimension") != "store"
                    or p.get("metrics") != ["revenue"] or p.get("rank_by") != "change"
                    or p.get("sort") != "asc" or p.get("limit") != 1
                    or scope[0] != "ops" or scope[1] not in ("region", "group")
                    or not scope[2] or (scope[1] == "region" and
                        scope[2].removesuffix("区") != str(p.get("region", "")).removesuffix("区"))):
                return empty
        if p["intent"] in ("metric_rank", "multi_task"):
            store = resolved_store
            if p.get("store_id") and p["store_id"] != store:
                return empty
        else:
            store = p["store_id"]
        if not re.fullmatch(r"S[0-9]{4}", store) or (scope[1] == "store" and scope[2] != store):
            return empty
        history = target = ""
        if "metric_rank" in tasks or "diagnose" in tasks:
            if p["date_start"] == p["date_end"] and date.fromisoformat(p["date_end"]) <= date.fromisoformat(data_end):
                history = p["date_end"]
        if p["intent"] == "metric_rank" and not history:
            return empty
        if "schedule" in tasks or "inventory" in tasks:
            if p.get("target_date") and date.fromisoformat(p["target_date"]) >= date.fromisoformat(current_date):
                target = p["target_date"]
        state = dict(scope=scope, store=store, history=history, target=target,
                     day=current_date, cutoff=data_end)
        return {"next_memory": json.dumps(state, ensure_ascii=False)}
    except (KeyError, ValueError, TypeError, AttributeError):
        return empty
