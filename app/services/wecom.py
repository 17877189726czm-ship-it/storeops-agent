"""企业微信推送：配置群机器人 Webhook 时真实发送，否则模拟推送并落库留痕。

消息体使用企业微信群机器人 markdown 格式（msgtype=markdown），由店长在群内确认。
"""
from __future__ import annotations

from datetime import date
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from ..cache import cache
from ..config import settings
from ..models import WecomMessage
from .metrics import fmt_money_exact, weekday_cn

MAX_CONTENT_BYTES = 4000


def mask_webhook(url: str) -> str:
    """日志/界面中只显示 Webhook 的域名与路径前缀，避免泄露 key。"""
    if not url:
        return "模拟-店长群"
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/…/{parsed.path.rsplit('/', 1)[-1][:4]}****"


def _truncate_utf8(text: str, max_bytes: int = MAX_CONTENT_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    suffix = "\n…（内容过长已截断）".encode()
    return (raw[:max(0,max_bytes-len(suffix))] + suffix[:max_bytes]).decode("utf-8", errors="ignore")


def build_schedule_message(store_name: str, advice: dict) -> tuple[str, str]:
    """生成排班与备货建议的企业微信 markdown 消息。"""
    d = date.fromisoformat(advice["biz_date"])
    lines: list[str] = [
        f"### 📊 {store_name} 排班与备货建议（{d.month}月{d.day}日 {weekday_cn(d)}）",
        f"> 预测营业额 <font color=\"warning\">**{fmt_money_exact(advice['forecast_revenue'])}**</font> ｜ 预计客流 **{advice['forecast_traffic']} 人** ｜ 订单 **{advice['forecast_orders']} 单**",
    ]
    if advice.get("holiday_name"):
        lines.append(f"> 节假日因素：{advice['holiday_name']}（客流系数 ×{advice['holiday_factor']}）")
    lines.append("")
    lines.append("**一、高峰与人手**")
    peaks = advice.get("peak_hours") or []
    if peaks:
        lines.append("高峰时段：" + "、".join(f"{p['label']}（建议 {p['suggested_staff']} 人 / 当前 {p['current_staff']} 人）" for p in peaks))
    gap_shifts = [s for s in advice.get("shifts", []) if s["gap"] > 0]
    if gap_shifts:
        lines.append("**人手缺口**：" + "；".join(f"{s['name']}缺 {s['gap']} 人" for s in gap_shifts))
    else:
        lines.append("人手配置可覆盖高峰预估需求，无需增派。")
    lines.append("")
    lines.append("**二、排班建议**")
    for s in advice.get("shifts", []):
        gap_text = f"缺 {s['gap']} 人" if s["gap"] > 0 else (f"富余 {-s['gap']} 人" if s["gap"] < 0 else "持平")
        lines.append(f"- {s['name']}（{s['time']}）：建议 **{s['suggested']} 人**，当前 {s['current']} 人（{gap_text}）")
    lines.append("")
    lines.append("**三、备货提醒**")
    risks = advice.get("risks", [])
    if risks:
        for r in risks:
            lines.append(f"- <font color=\"warning\">{r['ingredient']}</font>：{r['detail']}（{r['risk_label']}）")
    buys = [p for p in advice.get("purchase", []) if p["suggested_purchase"] > 0]
    if buys:
        lines.append("- 建议采购：" + "、".join(f"{p['ingredient']} {p['suggested_purchase']:g}{p['unit']}" for p in buys[:5]))
    else:
        lines.append("- 现有库存可覆盖预测消耗，无需追加采购。")
    lines.append("")
    lines.append("请店长核对后回复「已确认」，如需调整请直接回复调整内容。")
    title = f"{store_name} {d.month}月{d.day}日排班与备货建议"
    return title, _truncate_utf8("\n".join(lines))


def build_diagnosis_message(store_name: str, store_id: str, record: dict) -> tuple[str, str]:
    """生成异常诊断提醒的企业微信 markdown 消息。"""
    d = date.fromisoformat(record["biz_date"])
    chg = record.get("changes", {})
    lines = [
        f"### ⚠️ 经营异常提醒｜{store_name}（{d.month}月{d.day}日）",
        f"> 严重度：<font color=\"warning\">**{record['severity']}**</font> ｜ 类型：**{record['rule_name']}**",
        "",
        f"**异常定位**：{record['main_cause']}",
        "",
        "**关键数据（对比同星期基线）**",
        f"- 营业额：{fmt_money_exact(record['target'].get('revenue'))}（{chg.get('revenue_chg', 0):+.1f}%）",
        f"- 客流：{record['target'].get('traffic', 0)} 人（{chg.get('traffic_chg', 0):+.1f}%）",
        f"- 客单价：¥{record['target'].get('avg_ticket', 0):.1f}（{chg.get('ticket_chg', 0):+.1f}%）",
        "",
        "**处置建议**",
        record["suggestion"],
        "",
        f"请 {store_name} 店长今日内跟进，并在企业微信回复处理结果。",
    ]
    title = f"{store_name} 经营异常提醒（{record['rule_name']}）"
    return title, _truncate_utf8("\n".join(lines))


def send_wecom(
    db: Session,
    *,
    msg_type: str,
    title: str,
    content_md: str,
    store_id: str | None = None,
    biz_date: date | None = None,
) -> dict:
    """发送企业微信消息（未配置 Webhook 时模拟推送），并记录到 wecom_messages 表。

    Args:
        db: 数据库会话
        msg_type: schedule | diagnosis | review
        title: 消息标题（用于留痕与列表展示）
        content_md: 企业微信 markdown 内容
        store_id: 关联门店
        biz_date: 关联业务日期

    Returns:
        推送记录字典（status 为 已模拟 / 已推送 / 失败）
    """
    webhook = settings.wecom_webhook_url.strip()
    status = "已模拟"
    response_text = "未配置 WECOM_WEBHOOK_URL，已模拟推送并留存消息记录"
    target = "模拟-店长群"
    if webhook:
        target = mask_webhook(webhook)
        try:
            resp = httpx.post(
                webhook,
                json={"msgtype": "markdown", "markdown": {"content": content_md}},
                timeout=settings.wecom_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("errcode") == 0:
                status = "已推送"
                response_text = "企业微信接口返回 errcode=0"
            else:
                status = "失败"
                code = data.get("errcode")
                response_text = f"企业微信拒绝请求，错误码 {code}" if type(code) is int else "企业微信响应异常"
        except Exception as exc:  # noqa: BLE001 推送失败不阻断主流程，留痕便于排查
            status = "失败"
            response_text = f"推送异常：{type(exc).__name__}"

    msg = WecomMessage(
        store_id=store_id, biz_date=biz_date, msg_type=msg_type, title=title,
        content=content_md, status=status, target=target, response_text=response_text,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    cache.invalidate_prefix("overview:")
    return {
        "id": msg.id,
        "store_id": msg.store_id,
        "biz_date": msg.biz_date.isoformat() if msg.biz_date else None,
        "msg_type": msg.msg_type,
        "title": msg.title,
        "content": msg.content,
        "status": msg.status,
        "target": msg.target,
        "response_text": msg.response_text,
        "created_at": msg.created_at.isoformat(timespec="seconds") if msg.created_at else None,
    }
