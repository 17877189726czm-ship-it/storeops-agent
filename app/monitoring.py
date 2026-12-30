"""Bounded process-local request traces. Never retain payloads or exception messages."""
import json
import logging
import math
import time
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from threading import Lock

from .config import settings

PATH = "/api/admin/monitoring"
_current = ContextVar("request_trace", default=None)
_recent = deque(maxlen=1000)
_lock = Lock()
_logger = logging.getLogger("uvicorn.error")


def headers():
    row = _current.get()
    return {"X-Trace-ID": row["id"]} if row else {}


def error(exc):
    row = _current.get()
    if row:
        row["error"] = type(exc).__name__


def finish_qa(log_id, fallback=None, outcome=None, timings=None):
    row = _current.get()
    if row:
        row.update(log_id=log_id, fallback=fallback, outcome=outcome)
        if timings:
            keys = ("parse_ms", "lookup_ms", "data_ready_ms", "first_text_ms", "narrative_ms",
                    "context", "rules", "execution")
            row["timings"] = {k: timings[k] for k in keys if timings.get(k) is not None}


def cache_failure(exc):
    row = _current.get()
    if row:
        row["cache_error"] = type(exc).__name__


def cache_read(backend, hit):
    row = _current.get()
    if row:
        row[backend]["reads"] += 1
        row[backend]["hits"] += int(hit)


@contextmanager
def model_call(provider, step):
    row = _current.get()
    if not row:
        yield
        return
    call = dict(provider=provider, step=step, ok=False)
    row["calls"].append(call)
    start = time.perf_counter()
    try:
        yield
        call["ok"] = True
    except BaseException as exc:
        call["error"] = type(exc).__name__
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(code, int):
            call["http_status"] = code
        raise
    finally:
        call["ms"] = round((time.perf_counter() - start) * 1000, 2)


def chat_usage(data):
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        usage(metadata.get("usage"))


def usage(data):
    """The gateways execute calls sequentially within each request."""
    row = _current.get()
    if not row or not row["calls"] or not isinstance(data, dict):
        return
    call = row["calls"][-1]
    def tokens(key):
        n = data.get(key)
        return n if type(n) is int and 0 <= n <= 10**9 else None

    total = tokens("total_tokens")
    prompt, completion = tokens("prompt_tokens"), tokens("completion_tokens")
    if total is not None:
        call["tokens"] = total
    elif None not in (prompt, completion):
        call["tokens"] = prompt + completion
    currency = data.get("currency")
    if currency in ("CNY", "USD"):
        try:
            price = Decimal(str(data.get("total_price")))
            if price.is_finite() and 0 <= price <= 10**9:
                call.update(price=float(price), currency=currency)
                return
        except (InvalidOperation, ValueError, OverflowError):
            pass
    a, b = settings.qwen_input_cny_per_million, settings.qwen_output_cny_per_million
    if call["provider"] == "qwen" and None not in (prompt, completion, a, b):
        call.update(estimated_cny=(prompt*a + completion*b)/10**6)


class TraceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path.rstrip("/") == PATH:
            return await self.app(scope, receive, send)
        row = dict(id=uuid.uuid4().hex, utc=datetime.now(timezone.utc).isoformat(),
                   status=500, calls=[], redis=dict(reads=0, hits=0), memory=dict(reads=0, hits=0))
        scope.setdefault("state", {})["trace_id"] = row["id"]
        token = _current.set(row)
        start = time.perf_counter()

        async def traced_send(message):
            if message["type"] == "http.response.start":
                row["status"] = message["status"]
                message.setdefault("headers", []).append((b"x-trace-id", row["id"].encode()))
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        except BaseException as exc:
            error(exc)
            raise
        finally:
            _current.reset(token)
            row["route"] = getattr(scope.get("route"), "path", "unknown")
            row["ms"] = round((time.perf_counter()-start)*1000, 2)
            row["failed"] = bool(row.get("error") or row["status"] >= 500 or row.get("outcome") == "failed")
            row["alert"] = bool(row["failed"] or row.get("cache_error") or row.get("fallback") or row.get("outcome") == "partial"
                                or any(not c["ok"] for c in row["calls"]))
            with _lock:
                _recent.append(row)
            if row["alert"]:
                _logger.warning("storeops_trace %s", json.dumps(row, ensure_ascii=True))


def _rate(n, total):
    return round(100*n/total, 2) if total else None


def _stats(items):
    times = sorted(i["ms"] for i in items)
    return dict(count=len(times), avg_ms=round(sum(times)/len(times), 2) if times else None,
                p95_ms=times[math.ceil(.95*len(times))-1] if times else None)


def snapshot(trace_id=None):
    with _lock:
        rows = list(reversed(_recent))
    calls = [c for r in rows for c in r["calls"] if "ms" in c]
    qa = [r for r in rows if "log_id" in r]
    fallback = sum(bool(r.get("fallback")) for r in qa)
    caches = {}
    for backend in ("redis", "memory"):
        reads = sum(r[backend]["reads"] for r in rows)
        hits = sum(r[backend]["hits"] for r in rows)
        caches[backend] = dict(reads=reads, hits=hits, hit_pct=_rate(hits, reads))
    models = {}
    for provider in sorted({c["provider"] for c in calls}):
        subset = [c for c in calls if c["provider"] == provider]
        ok = sum(c["ok"] for c in subset)
        models[provider] = dict(**_stats(subset), success=ok, success_pct=_rate(ok, len(subset)))

    def amount(key, currency=None):
        values = [Decimal(str(c[key])) for c in calls if key in c and
                  (currency is None or c.get("currency") == currency)]
        return float(sum(values)) if values else None

    details = [r for r in rows if r["id"] == trace_id] if trace_id else rows[:15]
    return dict(requests=_stats(rows), failed=sum(r["failed"] for r in rows),
                rejected=sum(400 <= r["status"] < 500 for r in rows),
                qa=len(qa), fallback=fallback, fallback_pct=_rate(fallback, len(qa)),
                caches=caches, models=models, calls=len(calls),
                tokens=sum(c.get("tokens", 0) for c in calls),
                token_samples=sum("tokens" in c for c in calls),
                price_samples=sum("price" in c for c in calls),
                estimate_samples=sum("estimated_cny" in c for c in calls),
                cny=amount("price", "CNY"), usd=amount("price", "USD"),
                estimated_cny=amount("estimated_cny"), traces=details,
                alerts=[] if trace_id else [r for r in rows if r["alert"]][:10])
