"""Dify 多任务演示。输入均为字符串。"""
import json
from datetime import date, timedelta


def main(params, current_date, data_end):
    def stop(msg):
        return dict(status="stop", message=msg, plan="", summary="")

    try:
        p = json.loads(params)
        today = date.fromisoformat(current_date)
        cutoff = date.fromisoformat(data_end)
        if not isinstance(p, dict) or p.get("intent") != "multi_task":
            return stop("请绑定 02.params 并检查多任务路由。")
        tasks = p["tasks"]
        names = {"metric_rank": "营业额降幅排名", "diagnose": "诊断",
                 "schedule": "排班", "inventory": "备货"}
        if (not isinstance(tasks, list) or len(set(tasks)) < 2
                or not set(tasks) <= names.keys()):
            return stop("当前支持营业额降幅排名、诊断、排班与备货组合。其他任务请分别提问。")
        tasks = [t for t in names if t in tasks]
        scope = p["scope_type"]
        value = p["scope_value"].strip().upper()
        store = p.get("store_id", "").strip().upper()
        q = p["query"]
        east = ("华东", "华东区")
        if (p.get("permission_conflict") is not False or p["role"] not in ("ops", "manager")
                or scope not in ("region", "store", "group") or not value
                or (p["role"] == "manager" and scope != "store")
                or (scope == "store" and store != value)
                or (scope == "region" and value not in east)
                or p.get("region") not in ("", None, *east)):
            return stop("请求超出授权或演示范围。")
        if p.get("city") or p.get("store_name"):
            return stop("请使用华东区或门店编号。")
        rank = "metric_rank" in tasks
        if rank:
            if scope == "store" or store or (scope == "group" and p.get("region") not in east):
                return stop("仅支持授权运营人员对华东区整体排名，请勿预填门店。")
            if (p.get("metrics") != ["revenue"] or p.get("dimension") != "store"
                    or (p.get("rank_by"), p.get("sort"), p.get("limit")) != ("change", "asc", 1)):
                return stop("当前只支持按营业额降幅定位一家门店。")
        elif store not in ("S0001", "S0007", "S0013", "S0019"):
            return stop("请指定演示门店 S0001、S0007、S0013 或 S0019。")
        if data_end != "2026-12-17" or cutoff > today:
            return stop("模拟数据截止日为 2026-12-17，请核对日期。")
        if rank or "diagnose" in tasks:
            if p.get("date_start") != data_end or p.get("date_end") != data_end:
                return stop("多任务历史分析仅支持 2026-12-17 当天。")
            if "昨天" in q and today - timedelta(days=1) != cutoff:
                return stop("昨天不在演示数据范围内。")
        if "inventory" in tasks and not any(w in q for w in ("备货", "补货", "采购建议", "订货")):
            return stop("组合任务仅支持备货计划，库存查询请单独提问。")
        if "schedule" in tasks or "inventory" in tasks:
            target = date.fromisoformat(p["target_date"])
            if not max(today, cutoff + timedelta(days=1)) <= target <= cutoff + timedelta(days=21):
                return stop("计划日期须不早于今天，且在 2026-12-18 至 2027-01-07 之间。")
            if "明天" in q and target != today + timedelta(days=1):
                return stop("请核对明天的计划日期。")
        p.update(tasks=tasks, store_id=store, snapshot_date=data_end, inventory_mode="plan")
        return dict(status="ok", message="", plan=json.dumps(p, ensure_ascii=False),
                    summary=" → ".join(names[t] for t in tasks))
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return stop("请检查 02.params、分析日期和计划日期。")
