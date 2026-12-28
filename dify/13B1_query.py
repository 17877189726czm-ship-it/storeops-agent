"""Dify 普通问数专用。输入 02.params；仅输出接口允许的字段。"""
import json
import re
from datetime import date


def main(params):
    def stop(message):
        return dict(status="stop", request_body="", message=message)

    try:
        p = json.loads(params)
        if (p["intent"] != "metric_query" or p["tasks"] != ["metric_query"]
                or p["permission_conflict"] is not False or p["need_clarification"] is not False):
            return stop("请先完成普通问数的意图和权限校验。")
        scope, value = p["scope_type"], p["scope_value"].strip().upper()
        store = p.get("store_id", "").strip().upper()
        east = ("华东", "华东区")
        if p["role"] not in ("ops", "manager") or (p["role"] == "manager" and scope != "store"):
            return stop("请核对角色和授权范围。")
        if scope == "store":
            if not value or store != value:
                return stop("仅允许查询本人授权门店。")
        elif scope != "region" or value not in east:
            return stop("本次联调仅支持华东区及其授权门店。")
        if p.get("region") not in ("", None, *east) or (store and not re.fullmatch(r"S[0-9]{4}", store)):
            return stop("请核对华东区门店编号。")
        condition = p.get("condition") or {}
        if (p.get("city") or p.get("store_name") or p.get("dimension") not in ("", None, "none", "region", "store")
                or condition.get("operator") or condition.get("metric") or condition.get("value") is not None):
            return stop("当前只支持区域合计或指定编号的单店查询，暂不支持其他筛选。")
        if not store and re.search(r"各店|各门店|每家|每个门店|分别|逐店|分门店|按门店", p["query"]):
            return stop("请指定一家门店编号或查询区域合计。")
        metrics = p["metrics"]
        allowed = ("revenue", "orders", "traffic", "avg_ticket", "conversion_rate", "waste_rate", "table_turnover")
        if not isinstance(metrics, list) or not 1 <= len(metrics) <= 3 or any(k not in allowed for k in metrics):
            return stop("请选择一至三个经营指标。")
        end = date.fromisoformat(p["date_end"] or p["date_start"])
        start = date.fromisoformat(p["date_start"] or end.isoformat())
        if not 0 <= (end-start).days <= 90:
            return stop("请指定连续 1 至 91 天的查询日期。")
        body = dict(region="华东", date=str(end), start_date=str(start), dimension="none", metrics=metrics)
        if store:
            body["store_id"] = store
        return dict(status="ok", request_body=json.dumps(body, ensure_ascii=False), message="")
    except (KeyError, ValueError, TypeError, AttributeError):
        return stop("请核对 02.params 绑定及查询日期。")
