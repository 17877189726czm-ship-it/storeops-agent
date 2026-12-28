"""8016 专用企微通知。只发送店长明确提交的任务，机器人不接收群聊回复。"""
import hashlib
import re
from datetime import datetime, timedelta

import httpx
from dotenv import dotenv_values
from sqlalchemy import select, update

from ..config import settings
from ..database import SessionLocal
from ..models import Account, QaLog, StoreNotice
from .chatflow_insights import store_metadata
from .wecom import _truncate_utf8

HOOKS = {}
STATES = {"queued":"待发送", "sending":"发送中", "retry":"等待重试", "sent":"企微接口已接收",
          "simulated":"已模拟", "failed":"发送失败", "unknown":"送达未知，请核对群消息", "cancelled":"已取消"}


def configure(path):
    HOOKS.clear()
    if not path.is_file():
        return
    config = dotenv_values(path, interpolate=False)
    if config.get("WECOM16_ENABLED") != "1":
        return
    url = config.get("WECOM16_S0145") or ""
    if not re.fullmatch(r"https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[a-zA-Z0-9_-]{16,128}", url):
        raise RuntimeError("请核对 .env.wecom16 中 S0145 的企业微信群机器人地址")
    HOOKS["S0145"] = url


def target(store):
    url = HOOKS.get(store)
    return ("live", hashlib.sha256(url.encode()).hexdigest()) if url else ("simulate", "")


def compose(log, store, advice):
    kind = advice["kind"]
    if kind not in ("经营诊断", "排班建议", "备货建议"):
        raise ValueError("不支持的建议")
    # 消息只包含已校验的本店回复，不附带用户原始问题、会话号或登录凭据。
    text = re.sub(r"https?://\S+|<[^>]*>", "", log.answer, flags=re.I).replace("@", "＠")
    title = f"【演示 · {kind}】{store} · {advice['day']} · #{log.id}"
    return title + "\n" + _truncate_utf8(text.strip(), 1700) + "\n请登录门店系统 → 经营问数 → 企微通知，按编号确认或拒绝。"


def transmit(url, content):
    try:
        response = httpx.post(url, json={"msgtype":"text","text":{"content":content}},
                              timeout=8, follow_redirects=False, trust_env=False)
        if response.status_code != 200:
            return "unknown", f"HTTP {response.status_code}"
        data = response.json()
        code = data.get("errcode") if isinstance(data, dict) else None
        if type(code) is not int:
            return "unknown", "未取得有效回执"
        if code == 0:
            return "sent", "接口已接收，等待店长处理"
        return "failed", f"企微错误码 {code}"
    except (httpx.ConnectTimeout, httpx.ConnectError):
        return "retry", "未建立连接"
    except (httpx.HTTPError, ValueError):
        return "unknown", "未取得回执，不自动重发"


def deliver(db, notice_id):
    now = datetime.now()
    claimed = db.execute(update(StoreNotice).where(
        StoreNotice.id == notice_id, StoreNotice.state.in_(("queued","retry")),
        StoreNotice.due <= now, StoreNotice.attempts < 3
    ).values(state="sending", attempts=StoreNotice.attempts+1, updated_at=now))
    db.commit()
    if not claimed.rowcount:
        return
    msg = db.get(StoreNotice, notice_id, populate_existing=True)
    user = db.get(Account, msg.account_id, populate_existing=True)
    log = db.get(QaLog, msg.log_id, populate_existing=True)
    data = store_metadata(log.parsed_json, msg.store_id) if log else None
    if not (settings.auth_enabled and user and user.enabled and user.role == "manager"
            and user.scope_value == msg.store_id
            and settings.dify_chatflow_grants.get(user.id) == "store:"+msg.store_id
            and data and data.get("advice") and log.session_id.startswith(user.id+".")
            and log.mode == "chatflow" and log.role == "manager"
            and target(msg.store_id) == (msg.mode,msg.destination)):
        state, detail = "cancelled", "授权或目标已变更，未发送"
    elif msg.mode == "simulate":
        state, detail = "simulated", "仅本机留痕，未发送至企业微信"
    else:
        db.commit()
        state, detail = transmit(HOOKS[msg.store_id], msg.content)
    if state == "retry":
        if msg.attempts >= 3:
            state = "failed"
        else:
            msg.due = datetime.now()+timedelta(seconds=30*msg.attempts)
    msg.state, msg.detail = state, detail
    db.commit()


def tick():
    with SessionLocal() as db:
        now = datetime.now()
        db.execute(update(StoreNotice).where(StoreNotice.state=="sending",
            StoreNotice.updated_at < now-timedelta(minutes=5)).values(state="unknown",detail="任务中断，请核对群消息"))
        db.commit()
        ids = list(db.scalars(select(StoreNotice.id).where(StoreNotice.state.in_(("queued","retry")),
            StoreNotice.due <= now).order_by(StoreNotice.due).limit(3)))
        for notice_id in ids:
            deliver(db, notice_id)
