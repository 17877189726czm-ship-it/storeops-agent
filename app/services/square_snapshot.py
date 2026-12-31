"""Square sandbox batch snapshots. No writes to Store, DailyMetric or InventoryItem."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Column, JSON, String

from ..database import Base


class SquareSnapshot(Base):
    __tablename__ = "square_sandbox_snapshots"
    location_id = Column(String(64), primary_key=True)
    batch_id = Column(String(64), primary_key=True)
    payload = Column(JSON, nullable=False)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def cents(obj):
    require(obj["currency"] == "USD" and type(obj["amount"]) is int
            and obj["amount"] >= 0, "币种或金额字段异常")
    return obj["amount"]


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.tzinfo is not None, "来源时间缺少时区")
    return parsed


def transaction(site, ref, order, payment, refund, skus):
    loc = site["id"]
    require(site["country"] == "US" and site["currency"] == "USD" and site["status"] == "ACTIVE",
            "门店状态或币种不符")
    require(order["location_id"] == payment["location_id"] == loc
            and payment["order_id"] == order["id"]
            and order["reference_id"] == payment["reference_id"] == ref,
            "支付与订单或门店不匹配")
    require(order["state"] == payment["status"] == "COMPLETED", "订单或支付未完成")
    gross = cents(payment["amount_money"])
    require(gross == cents(order["total_money"]), "订单支付金额不一致")
    items = Counter()
    for line in order["line_items"]:
        qty = Decimal(line["quantity"])
        require(qty.is_finite() and 0 < qty <= 10000 and qty == int(qty), "菜品数量不合法")
        items[skus[line["catalog_object_id"]]] += int(qty)
    require(items, "空订单")
    paid_at = timestamp(payment["created_at"])
    zone = timezone.utc if site["timezone"] == "UTC" else ZoneInfo(site["timezone"])
    refunded = pending = 0
    detail = None
    if refund:
        require(refund["payment_id"] == payment["id"] and refund["location_id"] == loc,
                "退款与支付或门店不匹配")
        amount = cents(refund["amount_money"])
        require(0 < amount <= gross, "退款金额超出支付额")
        status = refund["status"]
        require(status in {"COMPLETED", "PENDING", "FAILED", "REJECTED"}, "未知退款状态")
        if status == "COMPLETED":
            refunded = amount
        elif status == "PENDING":
            pending = amount
        detail = dict(id=refund["id"], status=status, amount_cents=amount,
                      created_at=timestamp(refund["created_at"]).isoformat())
    actual = payment.get("refunded_money")
    require((cents(actual) if actual is not None else 0) == refunded, "支付侧与退款侧尚未对齐")
    return dict(reference=ref, order_id=order["id"], payment_id=payment["id"],
                paid_at=paid_at.isoformat(), business_date=paid_at.astimezone(zone).date().isoformat(),
                items=dict(items), gross_cents=gross, refunded_cents=refunded, pending_cents=pending,
                net_cents=gross-refunded, refund=detail)


def metrics(rows):
    return dict(paid_orders=len(rows), sold=sum(sum(row["items"].values()) for row in rows),
                **{k: sum(row[k] for row in rows) for k in
                   ("gross_cents", "refunded_cents", "pending_cents", "net_cents")})


def snapshot(site, batch, rows, inventory):
    require(rows and inventory, "交易或库存为空")
    for field in ("order_id", "payment_id", "reference"):
        require(len({r[field] for r in rows}) == len(rows), "重复交易")
    refunds = [r["refund"]["id"] for r in rows if r["refund"]]
    require(len(refunds) == len(set(refunds)), "重复退款")
    days = sorted({r["business_date"] for r in rows})
    return dict(source="square_sandbox", location_id=site["id"], batch_id=batch,
                scope="batch_only", currency="USD", timezone=site["timezone"],
                refund_basis="original_payment_date", synced_at=datetime.now(timezone.utc).isoformat(),
                summary=metrics(rows), daily={day: metrics([r for r in rows if r["business_date"] == day])
                                              for day in days}, transactions=rows, inventory=inventory)


def store(db, payload):
    db.merge(SquareSnapshot(location_id=payload["location_id"], batch_id=payload["batch_id"],
                            payload=payload))
    db.flush()
