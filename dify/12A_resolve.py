"""仅对明确的追问补齐参数。原始新问题继续走 01、02。"""
import json
import re
from datetime import date


def main(query, memory, role, scope_type, scope_value, current_date, data_end):
    def result(text, reason, retry_memory=""):
        return dict(resolved_query=text, reason=reason, blank="", retry_memory=retry_memory)

    try:
        m = json.loads(memory or "{}")
        scope = [role, scope_type, scope_value.strip().upper()]
        if (not isinstance(m, dict) or m.get("scope") != scope or not scope[2]
                or role not in ("ops", "manager") or scope_type not in ("store", "region", "group")
                or (role == "manager" and scope_type != "store")):
            return result(query, "无记忆或授权范围已改变")
        store = m["store"]
        if not re.fullmatch(r"S[0-9]{4}", store) or (
                scope_type == "store" and store != scope_value.strip().upper()):
            return result(query, "门店不匹配")
        today, cutoff = date.fromisoformat(current_date), date.fromisoformat(data_end)
        if m["day"] != current_date or m["cutoff"] != data_end:
            return result(query, "日期或数据版本已变化")
        if (not isinstance(m["history"], str) or not isinstance(m["target"], str)
                or cutoff > today or (m["history"] and date.fromisoformat(m["history"]) > cutoff)
                or (m["target"] and date.fromisoformat(m["target"]) < today)):
            return result(query, "记忆日期无效")
        retry_key = re.sub(r"[\s，,。？！?!]", "", query)
        retrying = "retry_query" in m
        if retrying and m["retry_query"] != retry_key:
            return result(query, "重试问题已改变，不继承旧门店")

        def followup(text, reason):
            # 只给已识别的短追问留一次重试。成功时 12D 会用正式记忆覆盖。
            if retrying:
                return result(text, "同题重试，已使用临时记忆")
            state = dict(scope=scope, store=store, day=current_date, cutoff=data_end,
                         history=m["history"], target=m["target"], retry_query=retry_key)
            if m.get("source") == "db":
                state["source"] = "db"
            return result(text, reason, json.dumps(state, ensure_ascii=False))

        q = re.sub(r"^(?:那家店|这家店|该门店|该店|这家门店|那么|那)", "", retry_key)
        if m.get("source") == "db":
            pair = re.fullmatch(r"(今天|明天|明日|后天|\d{4}-\d{2}-\d{2})?(?:的)?(?:排班[和与及、]?备货|备货[和与及、]?排班)(?:建议)?(?:呢)?", q)
            if pair:
                when = pair.group(1) or m["target"] or "明天"
                return followup(f"请给 {store} 生成{when}的排班和备货建议", "继承单店和计划日期")
            if re.fullmatch(r"(?:经营)?日报(?:呢)?", q):
                day = m["history"] or data_end
                return followup(f"生成 {store} 在 {day} 的经营日报", "继承门店，优先使用历史营业日")
            if re.fullmatch(r"(?:经营)?周报(?:呢)?", q):
                return followup(f"生成 {store} 最近7天的经营周报", "继承门店，使用截至数据截止日的七天")
        if re.fullmatch(r"(?:为什么|为何)(?:下降|下滑|会下降|会下滑)?(?:了|呢)?|原因(?:是什么|呢)?|分析一下原因", q):
            if m["history"] and date.fromisoformat(m["history"]) <= cutoff:
                return followup(f"诊断 {store} {m['history']} 的营业额异常，分析下降原因", "继承门店和历史日期")
        match = re.fullmatch(
            r"(今天|明天|后天|明日|\d{4}-\d{2}-\d{2})?"
            r"((?:应该|需要|要)?(?:安排|排)?(?:多少人|几个人|几人)(?:上班)?|怎么排班|排班|备货|怎么备货|补货|库存)(?:呢|建议)?", q)
        if match:
            when, task = match.groups()
            if task == "库存":
                return followup(f"查询 {store} {when or ''}的库存", "仅继承门店")
            if not when and m["target"] and date.fromisoformat(m["target"]) >= today:
                when = m["target"]
            action = "备货" if task in ("备货", "怎么备货", "补货") else "排班"
            return followup(f"请给 {store} 生成{when or '明天'}的{action}建议", "继承门店，显式日期优先")
    except (ValueError, TypeError, KeyError, AttributeError):
        return result(query, "记忆无效")
    return result(query, "保持原问题")
