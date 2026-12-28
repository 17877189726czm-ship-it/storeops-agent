"""Dify 13C1，普通查询仍走 13B。"""
import json
import re
from datetime import date


def main(params):
    def stop(text):
        return dict(status="stop", endpoint="", request_body="", message=text)

    try:
        p = json.loads(params)
        routes = {"metric_rank": "rank", "metric_trend": "trend", "metric_compare": "compare"}
        intent = p["intent"]
        if (intent not in routes or p["tasks"] != [intent] or p["permission_conflict"] is not False
                or p["need_clarification"] is not False):
            return stop("请核对问数意图及授权范围。")
        op = routes[intent]
        store = p["store_id"].strip().upper()
        scope, value = p["scope_type"], p["scope_value"].strip().upper()
        if (p["region"] not in ("", "华东", "华东区") or
                (store and not re.fullmatch("S[0-9]{4}", store))):
            return stop("当前网关只支持华东区及其授权门店。")
        if scope == "store":
            if not store or store != value or p["role"] not in ("manager", "ops") or op == "rank":
                return stop("门店账号仅支持本店趋势和周期对比。")
        elif scope != "region" or p["role"] != "ops" or value not in ("华东", "华东区"):
            return stop("请使用已授权的华东区账号。")
        cond = p.get("condition") or {}
        if (p["city"] or p["store_name"] or p.get("dimension") not in (None, "", "none", "region", "store")
                or cond.get("operator") or cond.get("value") is not None):
            return stop("暂不支持城市、店名或条件筛选，请按区域或门店编号查询。")
        metrics = p["metrics"]
        allowed = {"revenue", "orders", "traffic", "avg_ticket", "conversion_rate", "table_turnover", "waste_rate"}
        if not isinstance(metrics, list) or not 1 <= len(metrics) <= 3 or not set(metrics) <= allowed:
            return stop("请指定一至三个经营指标。")
        end = date.fromisoformat(p["date_end"])
        start = date.fromisoformat(p["date_start"] or p["date_end"])
        if not 0 <= (end-start).days <= 90 or (op == "trend" and start == end):
            return stop("请核对日期范围，趋势至少需要两天，最长支持 91 天。")
        body = dict(region="华东", date=str(end), start_date=str(start), metrics=metrics, dimension="none")
        if op == "rank":
            if (store or p.get("dimension") != "store" or p["rank_by"] not in ("value", "change")
                    or p["sort"] not in ("asc", "desc") or type(p["limit"]) is not int or not 1 <= p["limit"] <= 20):
                return stop("请按华东区门店排名，数量为 1 至 20 家。")
            body.update(dimension="store", rank_by=p["rank_by"], sort=p["sort"], limit=p["limit"])
        else:
            if re.search("同比|去年|上月|上个月|各门店|各店|逐店|分别对比各", p["query"]):
                return stop("目前支持单店或区域合计，周期对比仅支持紧邻的等长上期。")
            if store:
                body["store_id"] = store
        return dict(status="ok", endpoint=op, request_body=json.dumps(body, ensure_ascii=False), message="")
    except (KeyError, ValueError, TypeError, AttributeError):
        return stop("请核对 02.params、查询起止日期和排名参数。")
