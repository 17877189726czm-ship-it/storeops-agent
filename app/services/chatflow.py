"""登录后的 Chatflow 专用通道。云端会话标识不交给浏览器。"""
from .. import monitoring
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import httpx
from fastapi import HTTPException

from ..cache import cache
from ..config import settings
from ..models import QaLog
from .metrics import get_latest_date
from .nlu import parse_filters
from .chatflow_visual import enrich
from .chatflow_actions import next_steps
from .chatflow_insights import FALLBACKS, can_assess, clean_usage


def available(db):
    account = db.info.get("account")
    scope = db.info.get("scope")
    return bool(settings.auth_enabled and account and scope and
                account.role == "manager" and scope.type == "store" and
                settings.dify_chatflow_key.strip() and
                settings.dify_chatflow_grants.get(account.id) == "store:" + scope.value)


def external_user(account_id, store):
    return "web-" + hashlib.sha256(f"{account_id}:store:{store}".encode()).hexdigest()


def revenue_day(answer, inputs):
    """只接受 13B4 本店单日营业额的固定格式，不从自由文本猜测门店或日期。"""
    match = re.fullmatch(
        r"## 📊 门店经营数据查询\s+\*\*(S[0-9]{4}) · (\d{4}-\d{2}-\d{2})\*\*\s+"
        r"- 营业额 \*\*[\d,]+\.\d{2} 元\*\*\s+来源：FastAPI · SQLite 演示库", answer)
    if match and match[1] == inputs["scope_value"] and match[2] <= inputs["data_end"]:
        try:
            return date.fromisoformat(match[2]).isoformat()
        except ValueError:
            pass
    return None


def undated_metric(query, store):
    """仅匹配无日期的单店单指标，保留趋势、对比、筛选和明确日期。"""
    match = re.fullmatch(
        r"(?:请)?(?:帮我)?(?:查询|查一下|查|看看)?(?:(S[0-9]{4}|本店|我店)的?)?"
        r"(营业额|营收|销售额|订单量|订单数|客流量|客流|客单价|翻台率|成交转化率|转化率|损耗率)"
        r"(?:是多少|多少|是多少元)?[？?。]?", re.sub(r"\s+", "", query).upper())
    if match and match[1] in (None, store, "本店", "我店"):
        return match[2]
    return None


def cloud_timeout():
    # 限制建连和上传等待，保留模型原有的读取窗口。
    limit = settings.dify_timeout
    return httpx.Timeout(read=limit, connect=min(5, limit), write=min(10, limit), pool=min(5, limit))


def invoke(body):
    try:
        response = httpx.post(
            "https://api.dify.ai/v1/chat-messages",
            headers={**monitoring.headers(), "Authorization": "Bearer " + settings.dify_chatflow_key.strip()},
            json=body, timeout=cloud_timeout(), trust_env=False, follow_redirects=False)
        if response.status_code == 429:
            delay = response.headers.get("Retry-After", "").strip()
            if re.fullmatch(r"[0-9]{1,6}", delay) and int(delay) > 0:
                raise HTTPException(429, f"Dify 请求较多，请等待 {int(delay)} 秒后再提交",
                                    headers={"Retry-After":str(int(delay))})
            raise HTTPException(429, "Dify 请求较多，请稍后再提交")
        if response.status_code == 404 and body.get("conversation_id"):
            raise HTTPException(409, "云端会话不可用，请开启新对话")
        if response.status_code in (401, 403):
            raise HTTPException(502, f"Dify 应用鉴权失败（HTTP {response.status_code}），请核对服务密钥和 API 权限")
        if response.is_error:
            raise HTTPException(502, f"Dify 请求失败（HTTP {response.status_code}），请按提问时间核对应用运行日志")
        response.raise_for_status()
        obj = response.json()
        if isinstance(obj, dict) and obj.get("event") == "error":
            raise HTTPException(502, "Dify 工作流执行失败，请在运行日志中查看失败节点")
        answer = obj["answer"]
        if not isinstance(answer, str) or not answer.strip():
            raise HTTPException(502, "Dify 未返回有效回答，请检查该分支的直接回复节点和输出变量")
        cid = obj["conversation_id"]
        if not isinstance(cid, str) or str(UUID(cid)) != cid or settings.dify_chatflow_key.strip() in answer:
            raise ValueError
        if body.get("conversation_id", cid) != cid:
            raise HTTPException(409, "Dify 返回的会话与当前对话不一致，请开启新对话")
        metadata = obj.get("metadata")
        usage = clean_usage(metadata.get("usage")) if isinstance(metadata, dict) else {}
        return answer.strip(), cid, usage
    except (httpx.ConnectTimeout, httpx.PoolTimeout):
        raise HTTPException(504, "等待连接 Dify 超时，问题尚未发送。请检查网络后重试",
                            headers={"X-Chatflow-Recovery":"retry"}) from None
    except httpx.TimeoutException:
        raise HTTPException(504, "等待 Dify 响应超时，云端可能仍在处理。请先核对结果，避免重复提交") from None
    except httpx.ConnectError:
        raise HTTPException(502, "未能连接 Dify，请检查网络后重试",
                            headers={"X-Chatflow-Recovery":"retry"}) from None
    except httpx.HTTPError:
        raise HTTPException(502, "Web 与 Dify 的连接中断，请先核对云端结果，避免重复提交") from None
    except (ValueError, KeyError, TypeError):
        raise HTTPException(502, "Dify 返回内容未通过校验，请核对运行日志中的回答和会话状态") from None


def send(db, payload, sid):
    query = payload.query.strip()
    if not query:
        raise HTTPException(422, "问题不能为空")
    store = payload.scope.value
    if any(s != store for s in parse_filters(query)["store_ids"]):
        raise HTTPException(403, "店长仅可查询本店")
    now = datetime.now(timezone(timedelta(hours=8))).date()
    try:
        day = date.fromisoformat(settings.dify_chatflow_demo_day) if settings.dify_chatflow_demo_day else now
    except ValueError:
        raise HTTPException(503, "请核对演示日期配置") from None
    inputs = dict(role=payload.role, scope_type="store", scope_value=store,
                  current_date=str(day), data_end=str(get_latest_date(db)))
    user = external_user(db.info["account"].id, store)
    body = dict(inputs=inputs, query=query, response_mode="blocking", user=user, auto_generate_name=False)
    key = "chatflow:" + payload.session_id
    previous = cache.get_json(key)
    binding = hashlib.sha256((user + db.info["digest"] + settings.dify_chatflow_key +
                              json.dumps(inputs)).encode()).hexdigest()
    history = None
    if isinstance(previous, dict) and previous.get("binding") == binding:
        body["conversation_id"] = previous["id"]
        history = previous.get("metric_day")
        revenue_date = previous.get("revenue_day")
        if revenue_date and re.fullmatch(r"(为什么|为何)(下降|下滑)(了|呢)?[？?。]?", query):
            body["query"] = f"请诊断本店 {store} 在 {revenue_date} 的营业额下降原因"
    metric = undated_metric(query, store)
    if metric:
        resolved_day = history or inputs["data_end"]
        body["query"] = f"查询{store}在{resolved_day}的{metric}"
    start = time.perf_counter()
    with monitoring.model_call("dify", "chatflow"):
        answer, cid, *usage = invoke(body)
        if usage:
            monitoring.usage(usage[0])
    ms = round(1000 * (time.perf_counter() - start))
    parsed = dict(inputs, continued="conversation_id" in body, expanded=body["query"] != query)
    if metric:
        parsed.update(resolved_day=resolved_day, date_source="history" if history else "data_end")
    extra = enrich(db, answer, inputs)
    advice = next_steps(answer, inputs, extra)
    revenue_date = revenue_day(answer, inputs)
    # 兼容已发布的 13 系列节点固定尾注。网关可独立切换，避免误报云端使用的引擎。
    if settings.data_backend == "mysql":
        answer = answer.replace("SQLite 演示库", "门店演示快照")
    snapshot = dict(parsed, advice=advice, table=extra.get("table"), fallback=answer in FALLBACKS,
                    assessable=can_assess(query, extra, advice))
    if usage and usage[0]:
        snapshot["usage"] = usage[0]
    # Chatflow 返回自然语言，不能由 HTTP 成功推断业务命中。
    log = QaLog(session_id=payload.session_id, role=payload.role, query=query, mode="chatflow",
                intent="chatflow", parsed_json=json.dumps(snapshot, ensure_ascii=False), answer=answer, hit=False, latency_ms=ms)
    db.add(log)
    db.flush()
    log_id = log.id
    db.commit()
    cache.invalidate_prefix("qa-stats:")
    monitoring.finish_qa(log_id, "chatflow_fallback" if snapshot["fallback"] else None)
    visual = extra.get("visual")
    single_day = visual["period"] if visual and re.fullmatch(r"\d{4}-\d{2}-\d{2}", visual["period"]) else None
    cache.set_json(key, {"binding": binding, "id": cid, "revenue_day": revenue_date,
                         "metric_day": single_day}, ttl=3600)
    return dict(session_id=sid, log_id=log_id, mode="chatflow", intent="chatflow",
                parsed=parsed, answer_md=answer, latency_ms=ms, hit=None, advice=advice,
                fallback=snapshot["fallback"], assessable=snapshot["assessable"], **extra)
