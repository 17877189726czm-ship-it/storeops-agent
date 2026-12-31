"""可选账号认证。授权以路由模板和数据库内账号为准。"""
import hashlib
import json
import secrets
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import Account, LoginSession, Store
from .schemas import Scope

router = APIRouter(prefix="/api/auth", tags=["auth"])
READ = {
    "/api/qa/square",
    "/api/diagnosis/followups",
    "/api/meta", "/api/stores", "/api/stores/{store_id}", "/api/overview", "/api/live",
    "/api/knowledge/docs", "/api/knowledge/docs/{doc_id}", "/api/knowledge/search",
    "/api/diagnosis/summary", "/api/diagnosis/records", "/api/diagnosis/records/export",
    "/api/diagnosis/rules", "/api/schedule/options", "/api/schedule/advices",
    "/api/schedule/advice/{advice_id}", "/api/schedule/advice/{advice_id}/export",
    "/api/review/reports", "/api/review/reports/{report_id}", "/api/review/reports/{report_id}/export",
    "/api/auth/me", "/api/workflows/chatflow",
    "/api/workflows/chatflow/decisions",
    "/api/workflows/chatflow/insights", "/api/workflows/chatflow/insights.csv",
    "/api/workflows/chatflow/insights/misses",
    "/api/workflows/chatflow/notices",
}
WRITE = {
    "/api/qa/square",
    "/api/diagnosis/followups",
    "/api/qa/ask", "/api/qa/sessions/{session_id}/reset", "/api/qa/logs/{log_id}/feedback",
    "/api/qa/export", "/api/workflows/run", "/api/diagnosis/run", "/api/schedule/advice",
    "/api/review/generate", "/api/auth/logout", "/api/workflows/chatflow",
    "/api/workflows/chatflow/{log_id}/decision", "/api/workflows/chatflow/report",
    "/api/workflows/chatflow/{log_id}/assessment",
    "/api/workflows/chatflow/{log_id}/retest",
    "/api/workflows/chatflow/{log_id}/notice",
    "/api/workflows/chatflow/notices/{notice_id}/action",
}
_lock = threading.Lock()
_attempts = deque()


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,48}$")
    password: SecretStr


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return f"pbkdf2_sha256$600000${salt}${digest.hex()}"


def provision(db, username, password, role, value="", *, replace=False):
    Credentials(username=username, password=password)
    if not 12 <= len(password) <= 256:
        raise ValueError("密码长度应为 12 到 256 个字符")
    if role == "manager":
        valid = value and db.get(Store, value)
    elif role == "ops":
        valid = value and db.scalar(select(Store.id).filter_by(region=value).limit(1))
    else:
        valid = role == "admin" and not value
    if not valid:
        raise ValueError("角色或门店、区域范围无效")
    account = db.scalar(select(Account).filter_by(username=username))
    if account:
        if not replace:
            raise ValueError("账号已存在")
        db.execute(delete(LoginSession).filter_by(account_id=account.id))
    else:
        account = Account(id=secrets.token_hex(12), username=username)
        db.add(account)
    account.password_hash = password_hash(password)
    account.role, account.scope_value, account.enabled = role, value, True
    db.commit()
    return account


def disable(db, user):
    user.enabled = False
    db.execute(delete(LoginSession).filter_by(account_id=user.id))
    db.commit()


class PrivateResponseMiddleware:
    """覆盖普通 JSON、附件、流式结果以及鉴权失败响应。"""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not settings.auth_enabled or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, private_send)


def guard(request: Request, db: Session = Depends(get_db)):
    path = request.scope["route"].path
    if not settings.auth_enabled or not path.startswith("/api/") or path.startswith("/api/tools/"):
        return
    if path in ("/api/auth/status", "/api/auth/login"):
        return
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "请先登录")
    digest = hashlib.sha256(token.encode()).hexdigest()
    user = db.scalar(select(Account).join(LoginSession).where(
        LoginSession.digest == digest, LoginSession.expires_at > int(time.time()), Account.enabled.is_(True)))
    if not user:
        raise HTTPException(401, "登录已失效")
    db.info.update(account=user, digest=digest)
    if user.role == "admin":
        return
    if user.role not in ("manager", "ops") or not user.scope_value.strip():
        raise HTTPException(403, "账号范围无效")
    allowed = {"GET": READ, "POST": WRITE, "PATCH": {"/api/diagnosis/records/{record_id}"}}
    # 知识库维护接口逐篇校验账号范围和文档归属。
    catalog = {
        "GET": {"manage", "trash", "docs/{doc_id}/history"},
        "POST": {"docs", "import", "preview", "trash/{doc_id}/restore", "docs/{doc_id}/rollback/{number}"},
        "PUT": {"docs/{doc_id}"}, "DELETE": {"docs/{doc_id}"},
    }
    if path not in allowed.get(request.method, set()) and not (
        path.startswith("/api/knowledge/") and path.removeprefix("/api/knowledge/") in catalog.get(request.method, set())
    ):
        raise HTTPException(403, "仅管理员可操作")
    db.info["scope"] = Scope(type="store" if user.role == "manager" else "region", value=user.scope_value)


def restrict(db, region=None, store_id=None):
    scope = db.info.get("scope")
    if not scope:
        return region, store_id
    if scope.type == "store":
        if region or (store_id and store_id != scope.value):
            raise HTTPException(403, "仅允许本店")
        return None, scope.value
    if region and region != scope.value:
        raise HTTPException(403, "仅允许本区域")
    if store_id:
        store = db.get(Store, store_id)
        if not store or store.region != scope.value:
            raise HTTPException(403, "门店不在授权范围")
    return scope.value, store_id


def log_metadata(db, parsed):
    scope = db.info.get("scope")
    if scope:
        return dict(parsed, scope_type=scope.type, scope_value=scope.value)
    return parsed


def owns_log(db, log):
    account = db.info["account"]
    if not log or not log.session_id.startswith(account.id + "."):
        return False
    scope = db.info.get("scope")
    if not scope:
        return account.role == "admin"
    try:
        metadata = json.loads(log.parsed_json)
    except (TypeError, ValueError):
        return False
    return (log.role == account.role and isinstance(metadata, dict)
            and metadata.get("scope_type") == scope.type and metadata.get("scope_value") == scope.value)


def session_key(db, sid):
    user = db.info.get("account")
    if not user:
        return sid
    # 保留问答日志的账号前缀，调店或切换角色时隔离旧会话。
    binding = json.dumps([user.role, user.scope_value, sid], separators=(",", ":"))
    return user.id + "." + hashlib.sha256(binding.encode()).hexdigest()[:23]


def bind_question(db, payload):
    if "account" not in db.info:
        return payload, None
    sid = payload.session_id or secrets.token_hex(16)
    scope = db.info.get("scope")
    if scope:
        if ("role" in payload.model_fields_set and payload.role != db.info["account"].role
                or "scope" in payload.model_fields_set and payload.scope != scope):
            raise HTTPException(403, "角色或范围与账号不符")
        payload.role, payload.scope = db.info["account"].role, scope
    payload.session_id = session_key(db, sid)
    return payload, sid


@router.get("/status")
def status():
    return {"enabled": settings.auth_enabled}


@router.post("/login")
def login(payload: Credentials, request: Request, db: Session = Depends(get_db)):
    if not settings.auth_enabled:
        raise HTTPException(404)
    host = request.client.host if request.client else "-"
    with _lock:
        now = time.monotonic()
        while _attempts and _attempts[0][0] <= now - 60:
            _attempts.popleft()
        if len(_attempts) >= 300 or sum(ip == host for _, ip in _attempts) >= 30:
            raise HTTPException(429, "登录过于频繁，请稍后重试")
        _attempts.append((now, host))
    if not 1 <= len(payload.password.get_secret_value()) <= 256:
        raise HTTPException(401, "账号或密码错误")
    user = db.scalar(select(Account).filter_by(username=payload.username))
    salt = user.password_hash.split("$")[2] if user else None
    candidate = password_hash(payload.password.get_secret_value(), salt)
    if not user or not user.enabled or not secrets.compare_digest(user.password_hash, candidate):
        raise HTTPException(401, "账号或密码错误")
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = now + settings.auth_session_minutes * 60
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    db.add(LoginSession(digest=hashlib.sha256(token.encode()).hexdigest(), account_id=user.id, expires_at=expires))
    db.commit()
    return dict(access_token=token, token_type="bearer", expires_at=expires)


@router.get("/me")
def me(db: Session = Depends(get_db)):
    if not settings.auth_enabled:
        raise HTTPException(404)
    user = db.info["account"]
    return dict(username=user.username, role=user.role, scope=db.info.get("scope"))


@router.post("/logout")
def logout(db: Session = Depends(get_db)):
    if not settings.auth_enabled:
        raise HTTPException(404)
    db.execute(delete(LoginSession).filter_by(digest=db.info["digest"]))
    db.commit()
    return {"ok": True}
