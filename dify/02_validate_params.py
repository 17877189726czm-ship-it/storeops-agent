import json
import re
from datetime import date, timedelta


def main(
    llm_output: str,
    query: str,
    role: str,
    scope_type: str,
    scope_value: str,
    current_date: str,
    data_end: str
) -> dict:

    def result(status, message, data=None):
        data = data or {}

        return {
            "status": status,
            "message": message,
            "intent": data.get("intent", ""),
            "tasks": data.get("tasks", []),
            "params": json.dumps(
                data,
                ensure_ascii=False
            ),
            "debug": json.dumps(
                {
                    "status": status,
                    "message": message,
                    "data": data
                },
                ensure_ascii=False,
                indent=2
            )
        }

    # 1. 定义允许的业务任务
    allowed_tasks = {
        "metric_query",
        "metric_rank",
        "metric_trend",
        "metric_compare",
        "diagnose",
        "schedule",
        "inventory",
        "review",
        "knowledge"
    }

    allowed_intents = allowed_tasks | {
        "multi_task",
        "clarification",
        "unknown"
    }

    # 2. 定义允许的经营指标
    allowed_metrics = {
        "revenue",
        "traffic",
        "orders",
        "avg_ticket",
        "table_turnover",
        "waste_rate",
        "conversion_rate"
    }

    # 3. 校验用户输入
    if not query or not query.strip():
        return result("clarify", "请输入经营问题")

    if role not in {"manager", "ops"}:
        return result("error", "用户角色不合法")

    if scope_type not in {"group", "region", "store"}:
        return result("error", "数据范围类型不合法")

    if not scope_value or not scope_value.strip():
        return result("error", "数据范围值不能为空")

    if role == "manager" and scope_type != "store":
        return result("denied", "店长仅允许查询所属门店")

    # 在模型权限标记和门店比较前，先检查输入的编号格式。
    def valid_store(code):
        return bool(re.fullmatch(r"S[0-9]{4}", code))

    scope_value = scope_value.strip()
    if scope_type == "store":
        scope_value = scope_value.upper()
        if not valid_store(scope_value):
            return result("clarify", "门店授权编号格式错误，请核对输入参数 scope_value，应为 S 加四位数字，例如 S0001。")

    ids = set(re.findall(r"(?<![A-Z0-9])S[0-9][A-Z0-9]*", query.upper()))
    if any(not valid_store(code) for code in ids):
        return result("clarify", "问题中的门店编号格式错误，请使用 S 加四位数字，例如 S0001。")
    if scope_type == "store" and ids - {scope_value}:
        return result("denied", "您只能查询所属门店的数据")
    if len(ids) > 1:
        return result("clarify", "请每次指定一家门店，多个编号请分开查询。")

    # 4. 解析日期
    def parse_date(value):
        if not isinstance(value, str):
            raise ValueError()

        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError()

        return date.fromisoformat(value)

    try:
        today = parse_date(current_date)
        cutoff = parse_date(data_end)

        if cutoff > today:
            return result("error", "数据截止日期不能晚于当前日期")

    except ValueError:
        return result("error", "日期格式错误，请使用 YYYY-MM-DD")

    # 5. 清理大模型返回的文本
    text = (llm_output or "").strip()

    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(r"\s*```$", "", text)

    # 6. JSON 解析
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return result("error", "模型返回的 JSON 格式错误")

    if not isinstance(data, dict):
        return result("error", "模型输出必须为 JSON 对象")

    # 7. 校验意图
    intent = data.get("intent", "")

    if not isinstance(intent, str) or intent not in allowed_intents:
        return result("error", "无法识别业务意图")

    # 8. 校验布尔字段
    for field in ("permission_conflict", "need_clarification"):
        if type(data.get(field)) is not bool:
            return result("error", "模型返回的判断字段格式错误")

    if data["permission_conflict"]:
        return result("denied", "您没有权限查询该范围的数据")

    if intent == "unknown":
        return result("unknown", "暂不支持该业务问题")

    if data["need_clarification"] or intent == "clarification":
        question = data.get("clarification_question")

        if not isinstance(question, str) or not question.strip():
            question = "请补充您要查询的门店、日期或经营指标"

        return result("clarify", question)

    # 9. 校验任务列表
    tasks = data.get("tasks", [])

    if not isinstance(tasks, list) or not tasks:
        return result("error", "业务任务列表不能为空")

    if any(
        not isinstance(t, str) or t not in allowed_tasks
        for t in tasks
    ):
        return result("error", "存在不支持的业务任务")

    if intent == "multi_task" and len(tasks) < 2:
        return result("error", "复合意图至少需要两个任务")

    if intent != "multi_task" and tasks != [intent]:
        return result("error", "业务意图与任务列表不一致")

    # 10. 校验经营指标
    metrics = data.get("metrics", [])

    if not isinstance(metrics, list):
        return result("error", "经营指标格式错误")

    if any(
        not isinstance(m, str) or m not in allowed_metrics
        for m in metrics
    ):
        return result("error", "存在不支持的经营指标")

    if any(t.startswith("metric_") for t in tasks) and not metrics:
        return result("clarify", "请说明需要查询的经营指标")

    # 11. 校验文本字段
    for field in (
        "region", "city", "store_id", "store_name",
        "date_start", "date_end", "target_date"
    ):
        if not isinstance(data.get(field, ""), str):
            return result("error", field + " 字段格式错误")

        data[field] = data.get(field, "").strip()

    # 12. 区域标准化
    def normalize_region(value):
        value = value.strip()

        if value.endswith("区"):
            value = value[:-1]

        return value

    region = normalize_region(data["region"])
    data["region"] = region

    # 13. 数据范围初步校验
    if scope_type == "region":
        user_region = normalize_region(scope_value)

        if region and region != user_region:
            return result(
                "denied",
                "您仅有权限查询" + user_region + "的数据"
            )

        data["region"] = user_region

    # 不用授权值覆盖模型结果，先核对问题、模型和授权三个来源。
    store = data["store_id"].upper()
    name = data["store_name"].upper()
    if re.fullmatch(r"S[0-9]+", name):
        if store and store != name:
            return result("clarify", "门店名称与编号字段不一致，请确认门店编号。")
        store = name
        data["store_name"] = ""

    if store and not valid_store(store):
        return result("clarify", "解析出的门店编号格式异常，请核对门店编号。")
    if scope_type == "store" and store and store != scope_value:
        return result("denied", "您只能查询所属门店的数据")
    if store and ids and store not in ids:
        return result("clarify", "门店编号与原始问题不一致，请确认查询对象。")

    if ids:
        store = next(iter(ids))
    elif scope_type == "store":
        store = scope_value
    if intent == "diagnose" and not store and not data["store_name"]:
        return result("clarify", "请指定要诊断的门店编号，例如 S0001。")
    data["store_id"] = store

    # 14. 日期校验
    try:
        start = (
            parse_date(data["date_start"])
            if data["date_start"] else None
        )

        end = (
            parse_date(data["date_end"])
            if data["date_end"] else None
        )

        target = (
            parse_date(data["target_date"])
            if data["target_date"] else None
        )

    except ValueError:
        return result("error", "模型返回的日期不合法")

    if start and end and start > end:
        return result("error", "开始日期不能晚于结束日期")

    if intent == "review":
        if scope_type == "store" and re.search("全区|全国|全集团|整个区域|所有门店|各门店|华[东西南北中]区", query):
            return result("denied", "当前授权仅支持本店复盘。")
        if scope_type == "region" and re.search("全国|全集团|所有区域", query):
            return result("denied", "当前授权仅支持所属区域复盘。")
        weekly = bool(re.search("周报|周复盘|一周|近七天|近7天|上周|上星期", query))
        if re.search("本周|这周|月报|上月|本月|季度|年报|上上周|(?:上周|上星期)[一二三四五六日天]", query):
            return result("clarify", "当前支持单日、近7天或上个完整自然周，请指定复盘周期。")
        if re.search("上周|上星期", query):
            end = today - timedelta(days=today.weekday() + 1)
            start = end - timedelta(days=6)
        elif re.search("(?:近|过去)[7七]天|最近一周|过去一周", query):
            end = cutoff
            start = end - timedelta(days=6)
        elif "前天" in query:
            start = end = today - timedelta(days=2)
        elif "昨天" in query or "昨日" in query:
            start = end = today - timedelta(days=1)
        elif "今天" in query or "今日" in query:
            start = end = today
        elif re.search("明天|明日|后天", query):
            return result("no_data", "未来日期没有经营实绩。")
        else:
            if not start and not end and re.search(r"[0-9]月|[0-9]日|[0-9]{4}-|近.+天|过去.+天", query):
                return result("clarify", "请核对复盘日期，当前仅支持单日或连续7天。")
            end = end or start or cutoff
            if weekly and (not start or start == end) and "日报" not in query:
                start = end - timedelta(days=6)
            start = start or end
        if end > cutoff:
            return result("no_data", "当前经营数据仅更新至 " + data_end)
        if (end - start).days not in (0, 6) or ("日报" in query and start != end):
            return result("clarify", "请指定一个营业日或连续7天。")
        data.update(period_type="daily" if start == end else "weekly",
                    date_start=start.isoformat(), date_end=end.isoformat(), target_date="")
    # 单独排班查询的是计划日期，不要求已有该日实绩。
    elif intent == "schedule":
        if not store:
            return result("clarify", "请指定一家门店编号，例如 S0001。")
        if re.search("昨天|昨日|前天|上周|排了几|实际出勤", query):
            return result("clarify", "暂未接入历史排班和考勤记录，请指定计划日期。")
        offsets = {v for k, v in (("今天", 0), ("明天", 1), ("明日", 1), ("后天", 2)) if k in query}
        if len(offsets) > 1 or (start and end and start != end and not target):
            return result("clarify", "请指定一个排班日期。")
        if offsets:
            target = today + timedelta(days=offsets.pop())
        elif "元旦" in query and not target:
            target = date(today.year + 1, 1, 1)
        elif not target:
            target = start or end
            if not target and re.search(r"周|星期|下月|[0-9]月|[0-9]日|[0-9]{4}-", query):
                return result("clarify", "未识别排班日期，请指定具体年月日。")
            target = target or today + timedelta(days=1)
        if target < today or not 1 <= (target - cutoff).days <= 21:
            return result("clarify", "请指定不早于今天且在数据截止日后 21 天内的排班日期。")
        data.update(target_date=target.isoformat(), date_start="", date_end="")
    elif intent == "inventory":
        if not store:
            return result("clarify", "请指定一家门店编号，例如 S0001。")
        plan = bool(re.search("备货|补货|采购|进货|订货|买多少|补多少", query))
        if plan:
            offsets = {v for k, v in (("今天", 0), ("明天", 1), ("明日", 1), ("后天", 2)) if k in query}
            if len(offsets) > 1 or (start and end and start != end and not target):
                return result("clarify", "请指定一个备货日期。")
            if re.search("昨天|昨日|前天|上周", query):
                return result("clarify", "当前提供备货建议，不能查询历史采购记录。")
            if offsets:
                target = today + timedelta(days=offsets.pop())
            elif not target:
                target = start or end
                if not target and re.search(r"元旦|周|星期|下月|[0-9]月|[0-9]日|[0-9]{4}-", query):
                    return result("clarify", "请指定具体备货日期。")
                target = target or today + timedelta(days=1)
            if target < today or not 1 <= (target - cutoff).days <= 21:
                return result("clarify", "请指定不早于今天且在数据截止日后 21 天内的备货日期。")
        else:
            if any(d and d != cutoff for d in (start, end, target)) or re.search("明天|后天|明日", query):
                return result("no_data", "当前仅有 " + data_end + " 的库存快照。")
        data.update(inventory_mode="plan" if plan else "stock", snapshot_date=data_end,
                    target_date=target.isoformat() if plan else "", date_start="", date_end="")
    elif (start and start > cutoff) or (end and end > cutoff):
        return result(
            "no_data",
            "当前经营数据仅更新至 " + data_end
        )

    # 15. 排班默认日期
    if "schedule" in tasks and not target:
        data["target_date"] = (
            today + timedelta(days=1)
        ).isoformat()

    # 16. 校验排名参数
    if "metric_rank" in tasks:
        if data.get("rank_by") not in ("value", "change"):
            return result("error", "排名依据不合法")

        if data.get("sort") not in ("asc", "desc"):
            return result("error", "排序方式不合法")

    limit = data.get("limit", 5)

    if type(limit) is not int or not 1 <= limit <= 20:
        return result("error", "查询数量必须为 1 到 20")

    data["limit"] = limit

    # 17. 补充业务上下文
    data["query"] = query
    data["role"] = role
    data["scope_type"] = scope_type
    data["scope_value"] = scope_value

    return result("ok", "参数校验通过", data)
