import json
import re
from datetime import date


def main(params, status, resolved_store, current_date, data_end):
    empty = {"next_memory": ""}
    try:
        p = json.loads(params)
        if (status != "ok" or not re.fullmatch("S[0-9]{4}", resolved_store)
                or p["permission_conflict"] is not False or p["need_clarification"] is not False
                or p["intent"] not in ("metric_query", "metric_rank", "diagnose", "schedule", "inventory", "review") or p["tasks"] != [p["intent"]]):
            return empty
        scope = [p["role"], p["scope_type"], p["scope_value"].strip().upper()]
        if scope[1] == "store":
            if scope[0] not in ("manager", "ops") or scope[2] != resolved_store or p["intent"] == "metric_rank":
                return empty
        elif scope[:2] != ["ops", "region"] or scope[2] not in ("华东", "华东区"):
            return empty
        if p["intent"] != "metric_rank" and p["store_id"].strip().upper() != resolved_store:
            return empty
        today, cutoff = date.fromisoformat(current_date), date.fromisoformat(data_end)
        if cutoff > today:
            return empty
        day = target = ""
        if p["intent"] == "inventory" and (p["snapshot_date"] != data_end or p["inventory_mode"] not in ("stock", "plan")):
            return empty
        if p["intent"] == "schedule" or (p["intent"] == "inventory" and p["inventory_mode"] == "plan"):
            target = p["target_date"]
            plan = date.fromisoformat(target)
            if plan < today or not 1 <= (plan - cutoff).days <= 21:
                return empty
        elif p["intent"] == "review":
            start, end = date.fromisoformat(p["date_start"]), date.fromisoformat(p["date_end"])
            if end > cutoff or (end - start).days != {"daily": 0, "weekly": 6}[p["period_type"]]:
                return empty
            if start == end:
                day = str(end)
        elif p["intent"] != "inventory":
            day = p["date_end"]
            if p["date_start"] not in ("", day) or date.fromisoformat(day) > cutoff:
                return empty
        state = dict(source="db", scope=scope, store=resolved_store, day=current_date,
                     cutoff=data_end, history=day, target=target)
        return {"next_memory": json.dumps(state, ensure_ascii=False)}
    except (ValueError, KeyError, TypeError, AttributeError):
        return empty
