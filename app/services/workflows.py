"""混合编排：云端选择计划、本地限定范围执行、按证据编号生成摘要。"""
import json
import re
import time
from copy import deepcopy
from datetime import date, timedelta
from uuid import uuid4

import httpx

from .. import monitoring
from ..auth import log_metadata
from ..cache import cache
from ..config import settings
from ..models import QaLog, Store, WorkflowRun
from . import qa, dialogue
from .metrics import get_data_start, get_latest_date
from .nlu import cn_to_int, metric_followup, parse_with_rules
from .tool_executor import REGISTRY, Params, execute, scoped
from .workflow_gateway import Plan, Evidence, choose, retrieve

TITLES = {key: spec[1] for key, spec in REGISTRY.items()}
TOOLS = {key: spec[0] for key, spec in REGISTRY.items()}


def rules(q,parsed):
    if re.search("天气|股票|彩票|写.*诗|足球|电影",q):
        return Plan(tasks=["reject"])
    if (re.search("怎么排班|如何排班|怎么备货|怎么订货|如何订货", q)
            and re.search("今天|明天|明日|后天|这家|该店|本店|[sS][0-9]+",q)
            and not re.search("标准|制度|规定|指引|流程|口径",q)):
        return Plan(tasks=["schedule"])
    if parsed["intent"]=="knowledge":
        return Plan(tasks=["knowledge"])
    tasks = []
    low = bool(re.search("最低|最少|垫底|下降|减少|下滑|降幅|跌幅|倒数|营业额低",q))
    change = bool(re.search("下降|减少|下滑|降幅|跌幅|增长|涨幅",q))
    inventory = bool(re.search("库存|缺货|积压",q))
    if not inventory and (re.search("哪家|哪几家|哪个店|排行|排名|最低|最高|最多|最大|最少|最差|倒数|前[一二三四五六七八九十0-9]|TOP",q,re.I) or parsed["intent"]=="metric_rank"):
        tasks.append("rank")
    if inventory:
        tasks.append("inventory")
    if parsed["intent"]=="diagnose" or re.search("为什么|为何|诊断|原因|归因|怎么回事|异常分析",q):
        tasks.append("diagnosis")
    if parsed["intent"]=="schedule" or re.search("排班|备货|采购|订货|人手",q):
        tasks.append("schedule")
    elif re.search("预测|预估|预计", q) and re.search("营业额|营收|客流|订单", q):
        tasks.append("forecast")
    if re.search("日报|周报|复盘|经营报告",q):
        tasks.append("review")
    # 独立分句明确索要指标时，保留问数步骤，避免被后续任务覆盖。
    first, *rest = re.split(r"[，,；;。]|然后|再帮我", q)
    if (rest and tasks and tasks[0] in ("inventory","review","diagnosis")
            and qa_metric(first) and not re.search("原因|为什么|诊断|异常|复盘|库存|下降|趋势|对比|环比",first)):
        tasks.insert(0, "query")
    if not tasks:
        if "环比" in q or ("上上周" in q and "上周" in q.replace("上上周","")):
            tasks.append("compare")
        elif parsed["intent"]=="metric_trend":
            tasks.append("trend")
        elif re.search("经营|生意|业绩|门店|本店",q) or qa_metric(q):
            tasks.append("query")
        else:
            tasks.append("clarify")
    return Plan(tasks=tasks,rank_by="change" if change else "value",sort="asc" if low else "desc")


def qa_metric(q):
    from .nlu import detect_metrics
    return bool(detect_metrics(q))


def compatible(proposed, expected):
    # 模型不能跳过显式任务、追加副作用或改变排序口径。
    return (proposed.tasks == expected.tasks and ("rank" not in expected.tasks or
            (proposed.sort,proposed.rank_by)==(expected.sort,expected.rank_by)))


def citations(db,q,trace,local_only,scope=None):
    if not local_only and settings.workflow_dataset_key and settings.workflow_dataset_id:
        t = time.perf_counter()
        try:
            refs = retrieve(q)
            trace.append(dict(step="retrieval",provider="dify",status="success" if refs else "empty",
                              ms=round((time.perf_counter()-t)*1000)))
            if refs:
                return refs
        except Exception as exc:
            trace.append(dict(step="retrieval",provider="dify",status="failed",
                              error=type(exc).__name__,ms=round((time.perf_counter()-t)*1000)))
    start = time.perf_counter()
    refs = qa._exec_knowledge(db,q,get_latest_date(db),scope).get("citations",[])
    trace.append(dict(step="retrieval",provider=refs[0].get("retrieval","bm25") if refs else "local",
                      chunks=[r.get("chunk_id") for r in refs],status="success" if refs else "empty",
                      ms=round((time.perf_counter()-start)*1000)))
    return refs


def single_store_context(sid, role, scope, latest):
    """常规问数转排班或复盘时，仅承接同一权限范围内的单店查询。"""
    state = cache.get_json("qa:session:" + sid) or {}
    if state.get("role") != role or state.get("scope") != scope or state.get("latest") != str(latest):
        return {}
    prior = state.get("last_parsed") or {}
    if prior.get("intent") not in ("metric_query", "diagnose", "inventory", "metric_trend"):
        return {}
    filters = prior.get("filters") or {}
    ids = filters.get("store_ids") or ([scope["value"]] if scope["type"] == "store" else [])
    if len(ids) != 1 or not prior.get("date_range"):
        return {}
    return dict(store=ids[0], filters=filters, tasks=["query"],
                date_range=prior["date_range"], metrics=prior.get("metrics") or ["revenue"])


def _apply_history(db, q, parsed, explicit, history, scope, choice, sections):
    """就地补齐追问条件。显式选择优先，排名追问和单店追问分别处理。"""
    explicit_store = qa._resolve_store_mentions(db,q,parsed)
    if choice in ("value", "change"):
        for key in ("date_range", "filters", "metrics", "limit"):
            parsed[key] = deepcopy(history[key])
        parsed["condition"] = history.get("condition")
        explicit["limit"] = True
    # 回到首店只读当前已校验会话，后续仍由 scoped 核验门店范围。
    back = re.search(r"(?:最初|最开始|最早)(?:提到的)?那?家店|第一家提到的店", q)
    if back and not explicit_store and not explicit["filters"] and scope["type"] != "store":
        explicit_store = history.get("first_store")
        if explicit_store:
            parsed["filters"]["store_ids"] = [explicit_store]
        else:
            sections.append("请提供最初查询的门店名称或编号。")
    previous_top = history.get("top", [])
    ordinal = re.search(r"第([一二两三四五六七八九十0-9]+)(?:名|家)", q)
    if ordinal and not explicit_store and not explicit["filters"] and not re.search("排行|排名|最高|最低", q):
        pos = cn_to_int(ordinal[1]) or 0
        if not 1 <= pos <= len(previous_top):
            sections.append("上一轮没有对应名次，请先查询门店排名或指定门店。")
        else:
            explicit_store = previous_top[pos-1]
            parsed["filters"]["store_ids"] = [explicit_store]
    action = dialogue.action_followup(q)
    follow = bool(history and (
        ordinal or back or action or metric_followup(q)
        or re.search("该店|这家|它的|刚才|上面|那家|继续|^为什么|^那|^再|^只看|^换成|^换到|^改查|^改成|^改看|^本店|同一天|^同一家|^上周呢|^明天.*(排班|备货)", q)
    ))
    if (not explicit_store and not explicit["filters"] and scope["type"] != "store"
            and re.search("这家|该店|那家|同一家", q) and not history.get("store")):
        sections.append("请指定门店编号，或用“第一名”“第二家”选择刚才的排名结果。")
    if follow and not explicit["filters"] and not explicit_store and history.get("filters"):
        parsed["filters"] = deepcopy(history["filters"])
    rank_follow = (follow and not action and history.get("tasks", [])[:1] == ["rank"]
                   and not explicit_store and not re.search("这家|该店|那家|同一家|它的|为什么|排班|备货|诊断|原因|这间", q))
    if follow and not rank_follow and not explicit_store and not explicit["filters"] and history.get("store"):
        parsed["filters"]["store_ids"]=[history["store"]]
    if follow and explicit["filters"] and not explicit_store:
        old = history.get("filters", {})
        new = parsed["filters"]
        if not new["regions"] and not new["cities"]:
            new["regions"], new["cities"] = old.get("regions", []), old.get("cities", [])
        if not new["formats"] and "只看" in q:
            new["formats"] = old.get("formats", [])
    if follow and not explicit["time"]:
        parsed["date_range"]=history["date_range"]
    if follow and not explicit["metrics"]:
        parsed["metrics"]=history["metrics"]
    return explicit_store, follow, rank_follow


def _task_params(db, task, query, active, day, target, schedule_date, multiple, explicit_time):
    """营业日用于查历史数据，目标日只用于排班与预测。"""
    if task in ("schedule", "forecast", "diagnosis") and not target:
        raise ValueError("请先指定门店，或说明要按哪个指标选择一家门店。")
    start = date.fromisoformat(active["date_range"]["start"])
    if task == "diagnosis" and start != day:
        raise ValueError("单店归因请指定一个营业日。")
    target_date = None
    if task in ("schedule", "forecast"):
        if schedule_date:
            target_date = schedule_date
        elif multiple:
            target_date = date.today() + timedelta(days=2 if "后天" in query else 1)
        else:
            target_date = qa._schedule_target_date(db, query, active)
    return Params(
        query=query,
        date=None if task == "inventory" and (not explicit_time or re.search("当前库存|最新库存", query)) else day,
        period="weekly" if "周报" in query or (day - start).days == 6 else "daily",
        target_date=target_date,
    )


def _plan_text(task, store_name, schedule_day, output):
    """组装排班或预测说明，不修改工具返回的数据。"""
    if task=="forecast":
        return (
            f"**{store_name} · {schedule_day} 预测**\n\n"
            f"预计客流 {output['forecast_traffic']:,} 人，订单 {output['forecast_orders']:,} 单，"
            f"营业额 ¥{output['forecast_revenue']:,.2f}。预测值仅供排班备货参考。"
        )
    text = output.get("answer_md") or output.get("summary") or output["content_md"]
    if task=="schedule":
        text = f"**{store_name} · {schedule_day}**\n\n"+text
        text += "\n\n" + "\n".join(
            f"- {s['name']}（{s['time']}）建议 {s['suggested']} 人，当前 {s['current']} 人"
            for s in output["shifts"])
        buys = [f"{x['ingredient']} {x['suggested_purchase']:g}{x['unit']}"
                for x in output["purchase"] if x["suggested_purchase"] > 0]
        text += "\n\n**建议采购** " + ("、".join(buys) or "暂无需要补货的食材")
    return text


def run(db, payload, *, local_only=True, standard=False):
    original = payload.query.strip()
    q = dialogue.DECLINE.sub("下降最多", original).replace("存货", "库存")
    if not q:
        raise ValueError("请输入问题")
    scope = payload.scope.model_dump()
    if payload.role=="manager" and scope["type"]!="store":
        raise PermissionError("店长仅可查询本店")
    if scope["type"]!="group" and not scope["value"].strip():
        raise PermissionError("请指定数据范围")
    begin = time.perf_counter()
    sid = payload.session_id or uuid4().hex
    latest = get_latest_date(db)
    session_key = ("qa:dialogue:" if standard else "workflow:")+sid
    # 相同会话编号下切换角色、门店或运行模式均不沿用原上下文。
    history = cache.get_json(session_key) or {}
    if history.get("local_only") != local_only or history.get("latest") != str(latest):
        history = {}
    if history.get("scope")!=scope or history.get("role")!=payload.role:
        history = {}
    if standard and not history and dialogue.action_followup(q):
        history = single_store_context(sid, payload.role, scope, latest)
    context_done = time.perf_counter()
    pending = history.get("pending")
    choice = dialogue.choice(q, pending)
    next_pending = None
    trace, sections, refs, evidence = [], [], [], []
    if cache.degraded and not history and dialogue.needs_context(q):
        sections.append(dialogue.MISSING_CONTEXT)
    if choice == "cancel":
        sections.append("已取消周排名，请指定需要比较的时间范围。")
    elif choice == "schedule":
        q = q + "排班建议"
    elif choice:
        q = "营业额最低" if choice == "value" else "营业额下降最多"
    schedule_date = dialogue.split_schedule(q)
    if schedule_date and len(set(dialogue.FUTURE.findall(q))) > 1:
        sections.append("请先指定一个排班日期。")
    if schedule_date:
        q = dialogue.FUTURE.sub("", q)
    if re.search(r"平均单价", q) and not qa_metric(q):
        sections.append("您想看每笔订单的客单价，还是单个商品的平均售价？目前支持查询客单价。")
    if not history and re.fullmatch(r"(?:要|需要|应该)?准备多少[啊呢吗？?。]*", q.strip()):
        sections.append("请说明要准备哪种食材，或想安排哪个时段的人手。")
    if reason := dialogue.unsupported_metric(q):
        sections.append(reason)
    if choice == "schedule":
        schedule_date = date.fromisoformat(history["target_date"])
    if dialogue.NEIGHBOR.search(q):
        if scope["type"] == "store":
            raise PermissionError("店长仅可查询本店，不能查看其他门店的经营数据。")
        sections.append("请提供授权范围内的门店编号或完整店名。")
    if dialogue.PAST_SHIFT.search(q):
        sections.append("尚未接入历史实际排班和考勤记录，无法核实到岗人数。可以查询明天的排班建议。")
    chart = table = None
    status,mode,narrative = "success","rule","rule"
    try:
        parsed,explicit = parse_with_rules(q,latest)
    except ValueError:
        parsed,explicit = parse_with_rules("",latest)
        sections.append("无效日期，请核对月份和天数。")
    explicit_store, follow, rank_follow = _apply_history(
        db, q, parsed, explicit, history, scope, choice, sections,
    )
    expected = rules(q,parsed)
    if dialogue.adjacent_days(q) and explicit["metrics"]:
        yesterday = str(date.today() - timedelta(days=1))
        parsed["date_range"] = dict(start=yesterday, end=yesterday, label="昨天")
        expected = Plan(tasks=["compare"])
    elif choice == "schedule":
        expected = Plan(tasks=["schedule"])
    elif choice in ("value", "change"):
        expected = Plan(tasks=["rank"], rank_by=choice, sort=history["sort"] if pending == "week" else "asc")
    elif (not explicit["metrics"] and not follow and not choice and
          re.search(r"(?:哪家|哪个|哪些|谁)(?:门?店)?.{0,5}(?:最差|最好|表现|不太行|关注|较差|垫底|情况严重|差得多|出了问题|有点差)", q)):
        sections.append("想按哪个指标比较门店？可选营业额、客流或订单量，也可以查看降幅。")
        expected = Plan(tasks=["clarify"])
    elif not sections and dialogue.LOW.search(q) and not parsed["condition"] and not explicit_store:
        next_pending = "low"
        parsed["limit"] = 1
        expected = Plan(tasks=["clarify"])
        sections.append("想看营业额绝对值最低的门店，还是降幅最大的门店？回复“最低”或“降幅最大”。单日降幅默认对比前四个同星期营业日均值。")
    elif schedule_date and not sections and expected.tasks in (["query"], ["schedule"], ["trend"], ["knowledge"]):
        if "制度" not in q and "标准" not in q:
            expected = Plan(tasks=["trend" if parsed["intent"] == "metric_trend" else "query", "schedule"])
    elif schedule_date and "rank" in expected.tasks and "schedule" not in expected.tasks:
        expected = Plan(tasks=[*expected.tasks, "schedule"], sort=expected.sort, rank_by=expected.rank_by)
    if (re.search("明天|明日|后天",q) and expected.tasks[0] in ("query","rank","compare","trend","diagnosis")
            and "schedule" not in expected.tasks):
        sections.append("未来营业日没有实际经营数据。需要预测时请指定门店并询问排班建议。")
    if "本周" in q and "上周" in q and re.search("对比|比较|环比", q):
        sections.append("本周可能尚未结束，请改用近7天环比，或对比上周与上上周。")
    if expected.tasks == ["compare"] and not explicit["metrics"] and not follow:
        sections.append("请指定需要对比的经营指标。")
    if follow and (explicit["filters"] or explicit["time"] or explicit["metrics"]) and expected.tasks in (["query"], ["clarify"], ["trend"]):
        previous = history["tasks"][0]
        if previous == "rank" and rank_follow and "趋势" not in q:
            expected = Plan(tasks=["rank"], rank_by=history["rank_by"], sort=history["sort"])
            if not explicit["limit"]:
                parsed["limit"] = history["limit"]
            if not explicit["condition"] and not explicit["metrics"]:
                parsed["condition"] = history.get("condition")
        elif previous == "compare" and metric_followup(q):
            expected = Plan(tasks=["compare"])
        elif previous == "trend" and not explicit["time"]:
            expected = Plan(tasks=["trend"])
        elif expected.tasks == ["clarify"]:
            expected = Plan(tasks=["query"])
    if (rank_follow and expected.tasks == ["rank"] and expected.rank_by == "change"
            and parsed["date_range"]["label"] == "上周" and "上上周" not in q and "环比" not in q):
        next_pending = "week"
        sections.append("继续按原范围做门店排名，确认用上周整周与上上周整周比较变化率吗？回复“确认”或“取消”。")
    if next_pending:
        # 澄清期间不执行工具，也不继承上一次命中的单店。
        parsed["intent"] = "clarify"
    day = date.fromisoformat(parsed["date_range"]["end"])
    if expected.tasks[0] not in ("knowledge","schedule","forecast","clarify","reject"):
        earliest = get_data_start(db)
        if date.fromisoformat(parsed["date_range"]["start"]) < earliest:
            sections.append(f"查询超出可用日期，当前数据范围为 {earliest} 至 {latest}。")
    if (expected.tasks == ["review"] and explicit["time"]
            and (day-date.fromisoformat(parsed["date_range"]["start"])).days not in (0,6)):
        sections.append("复盘目前支持单日或连续七天，请调整日期。")
    if expected.tasks==["review"] and not explicit["time"] and not follow:
        day = min(latest,date.today()-timedelta(days=1))
        parsed["date_range"] = dict(start=str(day), end=str(day), label=str(day))
    shops = scoped(db,scope,parsed)
    target = shops[0].id if len(shops)==1 else ""
    if not target and re.search(r"本店|这家店|该店|同一家店", q) and not sections and "rank" not in expected.tasks:
        sections.append("请指定一家门店，避免把区域合计当作单店数据。")
    rules_done = time.perf_counter()
    plan = expected
    ranked_ids = history.get("top", []) if follow and not explicit["filters"] else []
    if "rank" in expected.tasks and len(expected.tasks)>1 and explicit["limit"] and parsed["limit"]>1:
        sections.append("后续诊断或排班需要一家门店，请指定门店或只选择排名第一家。")
    if sections or expected.tasks[0] in ("reject","clarify"):
        status="clarify"
        if not sections:
            sections.append("请提供经营指标、门店或业务问题，例如“华东昨天营业额最低的店是哪家”。")
    elif day>latest and expected.tasks[0] not in ("knowledge","schedule","forecast"):
        status="clarify"
        sections.append(f"{day} 数据尚未同步，数据截至 {latest}。")
    else:
        proposed = None
        if not local_only:
            proposed,mode = choose("plan",dict(query=q,previous_tasks=history.get("tasks",[]),
                                   date=str(day)),Plan,trace,lambda x:compatible(x,expected))
        plan = proposed or expected
        if not proposed:
            trace.append(dict(step="plan",provider="rule",status="success",ms=0))
        for task in plan.tasks:
            tick = time.perf_counter()
            step = dict(step=task,provider="local",status="success",tool=TOOLS[task])
            try:
                active = deepcopy(parsed)
                if target:
                    active["filters"]["store_ids"]=[target]
                if task=="rank":
                    active.update(sort=plan.sort,rank_by=plan.rank_by,dimension="store")
                    if len(plan.tasks)>1 or (not explicit["limit"] and re.search("哪家|最多|哪个店",q)):
                        active["limit"]=1
                    parsed["limit"]=active["limit"]
                if task=="knowledge":
                    refs = citations(db,q,trace,local_only,scope)
                    if not refs:
                        raise ValueError("暂无相关知识依据。")
                    text = "\n\n".join(f"《{r['title']}》" + (f" V{r['version']}" if r.get("version") else "") + f" {r['snippet']}" for r in refs)
                    output = {}
                else:
                    if task == "schedule" and schedule_date and not target and sections:
                        next_pending = "schedule"
                        raise ValueError(f"请先指定门店，回复门店编号即可继续生成 {schedule_date} 的排班建议。")
                    params = _task_params(db, task, q, active, day, target,
                                          schedule_date, len(plan.tasks) > 1, explicit["time"])
                    step["metrics"] = active["metrics"][:3]
                    step["date"] = str(day)
                    output = execute(db,TOOLS[task],params,scope,parsed=active)
                    if output.get("hit") is False:
                        raise ValueError(output["answer_md"])
                    if task=="rank":
                        top = output["facts"]["top"]
                        ranked_ids = [row["store_id"] for row in top]
                        if not top:
                            raise ValueError("未找到符合排名条件的门店。")
                        if len(top)==1 or len(plan.tasks)>1:
                            target=top[0]["store_id"]
                    if task=="diagnosis":
                        cause = output["facts"].get("matched",[])
                        refs = citations(db,(cause[0]["cause"] if cause else "经营异常")+" 巡店 排查",trace,local_only,scope)
                    if task in ("schedule", "forecast"):
                        step["target_date"] = str(params.target_date)
                        text = _plan_text(task, db.get(Store, target).name, params.target_date, output)
                    else:
                        text = output.get("answer_md") or output.get("summary") or output["content_md"]
                    chart = chart or output.get("chart")
                    table = table or output.get("table")
                step["store_id"]=target
                sections.append("## "+TITLES[task]+"\n\n"+text)
                evidence.append(next((l[:160] for l in text.splitlines() if l.strip() and not l.startswith(("#","|",">"))),TITLES[task]))
            except (TimeoutError, httpx.TimeoutException) as exc:
                status = "partial" if sections else "failed"
                step.update(status="failed", error=type(exc).__name__)
                sections.append(f"**{TITLES[task]}** 查询超时，请稍后重试。")
                break
            except KeyError as exc:
                status = "partial" if sections else "failed"
                step.update(status="failed", error=type(exc).__name__)
                sections.append(f"**{TITLES[task]}** 返回数据不完整，请稍后重试。")
                break
            except (ValueError, PermissionError) as exc:
                status="partial" if sections else "clarify"
                step["status"]="blocked"
                step["error"]=type(exc).__name__
                sections.append(f"**{TITLES[task]}** {exc}")
                break
            finally:
                step["ms"]=round((time.perf_counter()-tick)*1000)
                trace.append(step)
    if not local_only and evidence and status=="success":
        candidates = {str(i):re.sub(r"[\u4e00-\u9fff]{2,}店","目标门店",line) for i,line in enumerate(evidence)}
        selection,narrative=choose("summary",dict(evidence=candidates),Evidence,trace,
            lambda x:bool(x.evidence) and len(set(x.evidence))==len(x.evidence) and
            all(0<=i<len(evidence) for i in x.evidence),stage=plan.tasks[-1])
        if selection and len(sections)>1:
            sections.insert(0,"**要点**\n\n"+"\n\n".join(evidence[i] for i in selection.evidence))
    if not trace:
        trace.append(dict(step="plan", provider="rule", status="blocked", ms=0))
    if not local_only and evidence and status=="success" and narrative=="rule":
        trace.append(dict(step="summary",provider="rule",status="success",ms=0))
    finished = time.perf_counter()
    elapsed=round((finished-begin)*1000)
    timings = {
        "context": round(1000*(context_done-begin), 2),
        "rules": round(1000*(rules_done-context_done), 2),
        "execution": round(1000*(finished-rules_done), 2),
    }
    options = {"low": ("最低", "降幅最大"), "week": ("确认", "取消")}
    suggestions = [dict(type="ask", label=item, query=item) for item in options.get(next_pending, ())]
    if schedule_date:
        parsed["target_date"] = str(schedule_date)
    parsed.update(tasks=plan.tasks,selected_store=target,sort=plan.sort,rank_by=plan.rank_by)
    answer="\n\n".join(sections)
    log=QaLog(query=original,session_id=sid,role=payload.role,intent="workflow",parsed_json=json.dumps(log_metadata(db, parsed),ensure_ascii=False),
              answer=answer[:4000],mode=mode,narrative_mode=narrative,hit=status=="success",latency_ms=elapsed)
    db.add(log)
    db.flush()
    uid=uuid4().hex
    db.add(WorkflowRun(id=uid,log_id=log.id,status=status,steps_json=json.dumps(trace,ensure_ascii=False)))
    db.commit()
    if status=="success" or next_pending:
        state = dict(
            scope=scope, role=payload.role, local_only=local_only, latest=str(latest),
            first_store=history.get("first_store") or (target if status=="success" else ""),
            pending=next_pending, target_date=parsed.get("target_date"),
            top=[] if next_pending else ranked_ids, store="" if next_pending else target,
            condition=parsed["condition"], filters=parsed["filters"],
            # 计划日期只用于预测，随后复盘仍沿用上一轮的实际营业日。
            date_range=(history["date_range"] if follow and history.get("store") == target
                        and plan.tasks in (["schedule"], ["forecast"]) else parsed["date_range"]),
            metrics=parsed["metrics"], tasks=plan.tasks, limit=parsed["limit"],
            sort=plan.sort, rank_by=plan.rank_by,
        )
        cache.set_json(session_key, state, ttl=600 if next_pending else 3600)
    elif pending:
        cache.delete(session_key)
    cache.invalidate_prefix("qa-stats:")
    attempted = {e["step"] for e in trace if e["provider"] in ("dify", "qwen")
                 and e["step"] != "retrieval" and e["status"] == "failed"}
    recovered = {e["step"] for e in trace if e["provider"] in ("dify", "qwen") and e["status"] == "success"}
    monitoring.finish_qa(log.id, "workflow_fallback" if attempted - recovered else None, status, timings)
    return dict(workflow_id=uid,timings=timings,log_id=log.id,session_id=sid,intent="workflow",mode=mode,narrative_mode=narrative,
                status=status,hit=log.hit,parsed=parsed,answer_md=answer,chart=chart,table=table,steps=trace,
                citations=refs,suggestions=suggestions,scope_note="",footnotes=qa._footnotes(latest),latency_ms=elapsed)
