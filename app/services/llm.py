"""大模型网关：Dify Workflow（优先）→ 通义千问 DashScope（OpenAI 兼容）→ 规则兜底。

设计原则：任何外部模型调用失败都不阻断业务，返回 None 由调用方降级到本地规则/模板，
并在响应中通过 mode 字段明确告知用户当前是真实模型还是规则兜底。
"""
from __future__ import annotations

from .. import monitoring
import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import settings


@dataclass
class LLMResult:
    """一次模型调用结果。"""

    text: str
    provider: str  # dify | qwen
    node_ms: dict[str, float] | None = None


_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def extract_json(text: str) -> dict | None:
    """从模型输出中提取第一个 JSON 对象（兼容 markdown 代码块与前后解释文字）。"""
    if not text:
        return None
    cleaned = _JSON_FENCE.sub("", text).strip()
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


class LLMGateway:
    """统一封装 Dify 与通义千问调用，线程安全地缓存 Dify 应用模式。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dify_mode: str | None = None
        self._dify_mode_checked = False
        self.last_error: str = ""
        self._retry_at = 0.0

    def _record_dify_error(self, exc):
        self.last_error = f"Dify 调用失败：{type(exc).__name__}"
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
            raw = exc.response.headers.get("Retry-After", "").strip()
            seconds = int(raw) if re.fullmatch(r"[0-9]{1,6}", raw) else 10
            with self._lock:
                self._retry_at = max(self._retry_at, time.monotonic() + max(1, seconds))

    # ---------- 配置状态 ----------
    @property
    def dify_configured(self) -> bool:
        return bool(settings.dify_base_url.strip() and settings.dify_api_key.strip())

    @property
    def qwen_configured(self) -> bool:
        return bool(settings.dashscope_api_key.strip())

    @property
    def active_provider(self) -> str:
        if self.dify_configured:
            return "dify"
        if self.qwen_configured:
            return "qwen"
        return "rule"

    def status(self) -> dict:
        return {
            "mode": self.active_provider,
            "dify_configured": self.dify_configured,
            "dify_base_url": settings.dify_base_url.strip(),
            "dify_mode": self._dify_mode or (settings.dify_app_type if settings.dify_app_type != "auto" else "待首次调用检测"),
            "qwen_configured": self.qwen_configured,
            "qwen_model": settings.qwen_model,
            "last_error": self.last_error,
        }

    # ---------- Dify ----------
    def _detect_dify_mode(self) -> str:
        """通过 GET /v1/info 判断应用类型：workflow 或 chat。结果缓存。"""
        with self._lock:
            if self._dify_mode_checked and self._dify_mode:
                return self._dify_mode
            mode_cfg = settings.dify_app_type.lower()
            if mode_cfg in ("workflow", "chat"):
                self._dify_mode = mode_cfg
                self._dify_mode_checked = True
                return mode_cfg
            mode = "workflow"
            try:
                resp = httpx.get(
                    f"{settings.dify_base_url.rstrip('/')}/v1/info",
                    trust_env=settings.llm_trust_env,
                    headers={"Authorization": f"Bearer {settings.dify_api_key}"},
                    timeout=10.0,
                )
                resp.raise_for_status()
                info = resp.json()
                raw_mode = str(info.get("mode", "workflow")).lower()
                mode = "workflow" if "workflow" in raw_mode else "chat"
            except Exception as exc:  # noqa: BLE001 检测失败时默认按 workflow 尝试
                self.last_error = f"Dify /v1/info 检测失败，默认按 workflow 调用：{type(exc).__name__}"
            self._dify_mode = mode
            self._dify_mode_checked = True
            return mode

    def _dify_workflow(self, task: str, query: str, context: str) -> str:
        url = f"{settings.dify_base_url.rstrip('/')}/v1/workflows/run"
        resp = httpx.post(
            url,
            trust_env=settings.llm_trust_env,
            headers={**monitoring.headers(),
                "Authorization": f"Bearer {settings.dify_api_key}",
                "Content-Type": "application/json",
            },
            json={
                # Dify 工作流开始节点的输入变量约定：task / query / context（搭建步骤见 dify/README.md）
                "inputs": {"task": task, "query": query, "context": context},
                "response_mode": "blocking",
                "user": "store-ops-demo",
            },
            timeout=settings.dify_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return self._workflow_output(data)

    @staticmethod
    def _workflow_output(data):
        run_data = data.get("data") or {}
        monitoring.usage(run_data)
        if run_data.get("status") not in (None, "succeeded"):
            raise RuntimeError(f"Dify workflow 状态异常：{run_data.get('status')} {run_data.get('error')}")
        outputs = run_data.get("outputs") or {}
        for key in ("text", "answer", "result", "output", "report"):
            val = outputs.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, (dict, list)):
                return json.dumps(val, ensure_ascii=False)
        for val in outputs.values():
            if isinstance(val, str) and val.strip():
                return val.strip()
        raise RuntimeError(f"Dify workflow 输出为空：{json.dumps(outputs, ensure_ascii=False)[:200]}")

    def _dify_chat(self, task: str, query: str, context: str) -> str:
        url = f"{settings.dify_base_url.rstrip('/')}/v1/chat-messages"
        prompt = f"【任务】{task}\n【上下文】\n{context}\n\n【用户输入】\n{query}"
        resp = httpx.post(
            url,
            trust_env=settings.llm_trust_env,
            headers={**monitoring.headers(),
                "Authorization": f"Bearer {settings.dify_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "inputs": {},
                "query": prompt,
                "response_mode": "blocking",
                "conversation_id": "",
                "user": "store-ops-demo",
            },
            timeout=settings.dify_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        monitoring.chat_usage(data)
        answer = (data.get("answer") or "").strip()
        if not answer:
            raise RuntimeError("Dify chat 返回内容为空")
        return answer

    def stream_narrative(self, system, user):
        """只转发公开文本。完成事件确认后才把解读写进问答日志。"""
        if time.monotonic() < self._retry_at:
            return None
        try:
            mode = self._detect_dify_mode()
            prompt = self._compose_dify_prompt(system, user)
            body = {"response_mode":"streaming", "user":"store-ops-demo"}
            if mode == "workflow":
                path = "workflows/run"
                body["inputs"] = {"task":"qa_narrative", "query":user, "context":prompt}
            else:
                path = "chat-messages"
                body.update(inputs={}, query=prompt, conversation_id="")
            with monitoring.model_call("dify", "qa_narrative"), httpx.stream("POST", f"{settings.dify_base_url.rstrip('/')}/v1/{path}",
                              headers={**monitoring.headers(), "Authorization": f"Bearer {settings.dify_api_key}"},
                              json=body, timeout=settings.dify_timeout, trust_env=settings.llm_trust_env) as resp:
                resp.raise_for_status()
                if "application/json" in resp.headers.get("content-type", ""):
                    data = json.loads(resp.read())
                    if mode == "chat":
                        monitoring.chat_usage(data)
                    text = self._workflow_output(data) if mode == "workflow" else data.get("answer")
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError("empty")
                    return LLMResult(text=text.strip(), provider="dify")
                return (yield from self._read_narrative(resp.iter_lines(), mode))
        except Exception as exc:
            self._record_dify_error(exc)
            return None

    @staticmethod
    def _read_narrative(lines, mode):
        pieces = []
        node_ms = {}
        for line in lines:
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            item = json.loads(payload)
            event = item.get("event")
            if event == "node_finished":
                # 仅汇总耗时，节点输入、输出、提示词和内部标识不传给前端。
                node = item.get("data") or {}
                kind = node.get("node_type")
                elapsed = node.get("elapsed_time")
                if kind not in ("llm", "http-request", "knowledge-retrieval", "code"):
                    kind = "other"
                if isinstance(elapsed, (float, int)) and 0 <= elapsed < 86400:
                    node_ms[kind] = round(node_ms.get(kind, 0) + 1000*elapsed, 2)
                continue
            if event == "error":
                raise RuntimeError("stream_error")
            if event == "workflow_finished" and mode == "workflow":
                if (item.get("data") or {}).get("status") != "succeeded":
                    raise RuntimeError("workflow_failed")
                return LLMResult(text=LLMGateway._workflow_output(item), provider="dify", node_ms=node_ms)
            if event == "message_end" and mode == "chat":
                monitoring.chat_usage(item)
                text = "".join(pieces).strip()
                if not text:
                    raise ValueError("empty")
                return LLMResult(text=text, provider="dify", node_ms=node_ms)
            if mode == "workflow" and event == "text_chunk":
                chunk = item["data"].get("text")
            elif mode == "chat" and event in ("message", "agent_message"):
                chunk = item.get("answer")
            else:
                continue
            if isinstance(chunk, str) and chunk:
                pieces.append(chunk)
                yield chunk
        raise RuntimeError("stream_incomplete")

    def _call_dify(self, task: str, query: str, context: str) -> str:
        mode = self._detect_dify_mode()
        with monitoring.model_call("dify", task):
            if mode == "workflow":
                return self._dify_workflow(task, query, context)
            return self._dify_chat(task, query, context)

    # ---------- 通义千问 ----------
    def _call_qwen(self, system: str, user: str, json_mode: bool, *, event: dict | None = None, timeout: float | None = None) -> str:
        step = event["step"] if event and "step" in event else ("json" if json_mode else "text")
        with monitoring.model_call("qwen", step):
            return self._qwen_request(system, user, json_mode, event=event, timeout=timeout)

    def _qwen_request(self, system: str, user: str, json_mode: bool, *, event: dict | None = None, timeout: float | None = None) -> str:
        payload: dict[str, Any] = {
            "model": settings.qwen_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        resp = httpx.post(
            f"{settings.qwen_base_url.rstrip('/')}/chat/completions",
            trust_env=settings.llm_trust_env,
            headers={**monitoring.headers(),
                "Authorization": f"Bearer {settings.dashscope_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout or settings.llm_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        monitoring.usage(data.get("usage"))
        if event is not None:
            event["tokens"] = (data.get("usage") or {}).get("total_tokens")
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("通义千问返回内容为空")
        return content.strip()

    # ---------- 对外统一接口 ----------
    @staticmethod
    def _compose_dify_prompt(system: str, user: str, context: str = "") -> str:
        """拼出传给 Dify 工作流的完整提示词。

        Dify 工作流的 LLM 节点只读取开始节点的 ``context`` 变量，而调用方传入的 ``context``
        往往只是 last_parsed / facts 等补充 JSON，因此必须在这里合并 system + user + context，
        否则 Dify 侧收到的只有那一小段 JSON，结构化解析会直接失败。
        """
        parts = [p.strip() for p in (system, user) if p and p.strip()]
        extra = (context or "").strip()
        if extra and not any(extra in p for p in parts):
            parts.append("【补充上下文】\n" + extra)
        return "\n\n".join(parts)

    def generate_text(self, task: str, system: str, user: str, context: str = "") -> LLMResult | None:
        """生成自然语言文本（问数解读、排班说明、复盘报告）。失败返回 None 由调用方兜底。"""
        if self.dify_configured and time.monotonic() >= self._retry_at:
            try:
                prompt = self._compose_dify_prompt(system, user, context)
                return LLMResult(text=self._call_dify(task, user, prompt), provider="dify")
            except Exception as exc:  # noqa: BLE001
                self._record_dify_error(exc)
        if self.qwen_configured:
            try:
                return LLMResult(text=self._call_qwen(system, user, json_mode=False), provider="qwen")
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"通义千问调用失败：{type(exc).__name__}"
        return None

    def generate_json(self, task: str, system: str, user: str, context: str = "") -> LLMResult | None:
        """生成结构化 JSON（问数意图解析），失败返回 None 由规则解析兜底。"""
        if self.dify_configured and time.monotonic() >= self._retry_at:
            try:
                prompt = self._compose_dify_prompt(system, user, context)
                return LLMResult(text=self._call_dify(task, user, prompt), provider="dify")
            except Exception as exc:  # noqa: BLE001
                self._record_dify_error(exc)
        if self.qwen_configured:
            try:
                return LLMResult(text=self._call_qwen(system, user, json_mode=True), provider="qwen")
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"通义千问调用失败：{type(exc).__name__}"
        return None


llm_gateway = LLMGateway()
