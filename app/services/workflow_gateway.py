"""出站 Dify 调用。模型只选择工具与证据编号，不能指定 URL、门店权限或改写数值。"""
from .. import monitoring
import json
import time
from typing import Literal
import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import BASE_DIR, settings
from .llm import extract_json, llm_gateway
from .tool_executor import REGISTRY

PROMPTS = BASE_DIR/"dify"/"prompts"
Task = Literal[tuple(REGISTRY) + ("clarify", "reject")]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    tasks: list[Task] = Field(min_length=1,max_length=6)
    rank_by: Literal["value","change"] = "value"
    sort: Literal["asc","desc"] = "desc"

    @model_validator(mode="after")
    def order(self):
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError("重复任务")
        if len(self.tasks)>1 and set(self.tasks).intersection({"clarify","reject"}):
            raise ValueError("无效任务组合")
        if "rank" in self.tasks and self.tasks[0]!="rank":
            raise ValueError("先确定排名目标")
        if "review" in self.tasks and self.tasks[-1]!="review":
            raise ValueError("复盘须在最后")
        return self


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    evidence: list[int] = Field(max_length=3)


def cloud(key, task, system, user, event, chat=False, stage=False):
    endpoint = "chat-messages" if chat else "workflows/run"
    inputs = {"task":task,"query":user,"context":system+"\n"+user}
    body = {"inputs":inputs, "response_mode":"blocking","user":"store-ops-phase3"}
    if chat:
        body.update(inputs={},query=system+"\n"+user)
    elif stage:
        body["inputs"] = {"context":user}
    url = settings.dify_base_url.rstrip("/").removesuffix("/v1")
    r = httpx.post(f"{url}/v1/{endpoint}", headers={**monitoring.headers(), "Authorization":"Bearer "+key},
                   json=body, timeout=min(settings.workflow_timeout, settings.dify_timeout),trust_env=settings.llm_trust_env)
    r.raise_for_status()
    obj = r.json()
    data = obj if chat else obj["data"]
    monitoring.usage((obj.get("metadata") or {}).get("usage") if chat else data)
    event["run_id"] = obj.get("workflow_run_id") or data.get("id") or obj.get("message_id")
    event["tokens"] = data.get("total_tokens") or (obj.get("metadata") or {}).get("usage",{}).get("total_tokens")
    if chat:
        return obj["answer"]
    if data["status"]!="succeeded":
        raise ValueError("云端执行失败")
    out = data["outputs"]
    value = next(out[k] for k in ("text","answer","result","output","plan") if k in out)
    return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)


def choose(task, payload, schema, trace, validate, *, stage=""):
    system = (PROMPTS/("intent.md" if task=="plan" else "summary.md")).read_text(encoding="utf8")
    system += "\n仅输出满足以下 JSON Schema 的对象。\n" + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    chat = task=="plan" and bool(settings.workflow_chat_key)
    key = settings.workflow_chat_key if chat else settings.workflow_stage_keys.get(stage) or settings.dify_api_key
    providers = []
    if key and settings.dify_base_url:
        providers.append("dify")
    if llm_gateway.qwen_configured:
        providers.append("qwen")
    for provider in providers:
        repair = False
        for attempt in range(1, settings.workflow_attempts + 1):
            event = dict(step=task, provider=provider, attempt=attempt, status="failed", repair=repair)
            begin = time.perf_counter()
            retry = False
            try:
                request = dict(payload)
                if repair:
                    request["correction"] = "上次结果未通过校验。请按 JSON Schema 重新生成，不得添加未请求的任务或虚构证据编号。"
                user = json.dumps(request, ensure_ascii=False, default=str)
                if provider == "dify":
                    with monitoring.model_call("dify", task):
                        txt = cloud(key, task, system, user, event, chat, stage in settings.workflow_stage_keys)
                else:
                    txt = llm_gateway._call_qwen(system, user, json_mode=True, event=event,
                                                 timeout=min(settings.workflow_timeout, settings.llm_timeout))
                obj = schema.model_validate(extract_json(txt))
                if not validate(obj):
                    raise ValueError("计划或证据校验失败")
                event["status"] = "success"
                return obj, provider
            except Exception as exc:
                event["error"] = type(exc).__name__
                if isinstance(exc, httpx.HTTPStatusError):
                    code = event["http_status"] = exc.response.status_code
                    retry = code in (408, 500, 502, 503, 504)
                elif isinstance(exc, (ValueError, KeyError, StopIteration, TypeError)):
                    retry = repair = True
                elif isinstance(exc, httpx.TransportError):
                    retry = True
            finally:
                event["ms"] = round((time.perf_counter()-begin)*1000)
                trace.append(event)
            if not retry:
                break
            if attempt < settings.workflow_attempts:
                time.sleep(.1 * 2 ** (attempt - 1))
    return None, "rule"


def retrieve(query):
    url = settings.dify_base_url.rstrip("/").removesuffix("/v1")
    r = httpx.post(f"{url}/v1/datasets/{settings.workflow_dataset_id}/retrieve",
                   headers={"Authorization":"Bearer "+settings.workflow_dataset_key},
                   json={"query":query},timeout=min(settings.workflow_timeout, settings.dify_timeout),trust_env=settings.llm_trust_env)
    r.raise_for_status()
    citations = []
    for record in r.json()["records"][:3]:
        segment = record["segment"]
        citations.append(dict(index=len(citations)+1,id=segment["id"],title=segment["document"]["name"],
                              snippet=segment["content"][:450],source="Dify 知识库",doc_type="运营规范"))
    return citations
