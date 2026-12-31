"""Read-only Square Sandbox adapter. No customer/card data is persisted."""
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx

from ..services.square_snapshot import cents, require, timestamp

BASE = "https://connect.squareupsandbox.com/v2"
VERSION = "2026-12-16"


def stamp(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,192}", value), "交易 ID 不合法")
    return value


class Sandbox:
    def __init__(self, client, location):
        self.client = client
        self.loc = identifier(location)
        self.calls = self.retries = 0

    def get(self, path, **params):
        for attempt in range(4):
            self.calls += 1
            delay = 2 ** attempt
            try:
                if path == "/inventory/counts/batch-retrieve":
                    response = self.client.post(BASE + path, json=params)
                else:
                    response = self.client.get(BASE + path, params=params)
            except httpx.TransportError:
                if attempt == 3:
                    raise RuntimeError("Square 沙箱网络请求失败") from None
            else:
                if response.is_success:
                    data = response.json()
                    require(isinstance(data, dict) and not data.get("errors"), "Square 回读异常")
                    return data
                if response.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise RuntimeError(f"Square HTTP {response.status_code}")
                hint = response.headers.get("Retry-After", "")
                if hint.isdigit():
                    delay = max(delay, int(hint))
                    if delay > 60:
                        raise RuntimeError("Square 限流，请稍后重跑")
            self.retries += 1
            time.sleep(delay)

    def inventory(self):
        body = dict(location_ids=[self.loc], states=["IN_STOCK"])
        seen, balances = set(), {}
        while True:
            page = self.get("/inventory/counts/batch-retrieve", **body)
            for row in page.get("counts", []):
                require(row["location_id"] == self.loc and row["state"] == "IN_STOCK", "库存范围不符")
                qty = Decimal(row["quantity"])
                require(qty.is_finite(), "无效库存")
                balances[identifier(row["catalog_object_id"])] = str(qty)
            cursor = page.get("cursor")
            if not cursor:
                return dict(read_at=stamp(datetime.now(timezone.utc)), balances=balances)
            require(cursor not in seen, "库存游标重复")
            seen.add(cursor)
            body["cursor"] = cursor

    def site(self):
        site = next((x for x in self.get("/locations")["locations"] if x["id"] == self.loc), None)
        require(site and site["status"] == "ACTIVE" and site["country"] == "US"
                and site["currency"] == "USD", "需要已启用的美国美元沙箱门店")
        return site["timezone"]

    def changes(self, kind, origin, start, end):
        params = dict(location_id=self.loc, begin_time=stamp(origin), end_time=stamp(end),
                      updated_at_begin_time=stamp(start), updated_at_end_time=stamp(end), limit=100)
        seen = set()
        result = {}
        while True:
            page = self.get("/" + kind, **params)
            for row in page.get(kind, []):
                require(row["location_id"] == self.loc, "跨店交易")
                rid = identifier(row["id"])
                if rid not in result or timestamp(row["updated_at"]) > timestamp(result[rid]["updated_at"]):
                    result[rid] = row
            cursor = page.get("cursor")
            if not cursor:
                return result
            require(cursor not in seen, "Square 游标重复")
            seen.add(cursor)
            params["cursor"] = cursor

    def one(self, kind, rid):
        row = self.get(f"/{kind}s/{identifier(rid)}")[kind]
        require(row["id"] == rid and row["location_id"] == self.loc, "Square 关联交易不匹配")
        return row

    def fetch(self, origin, start, end, zone):
        payments = self.changes("payments", origin, start, end)
        refunds = self.changes("refunds", origin, start, end)
        links = {}
        for rid, refund in refunds.items():
            pid = identifier(refund.get("payment_id"))
            links.setdefault(pid, set()).add(rid)
            if pid not in payments:
                payments[pid] = self.one("payment", pid)
        orders = {}
        rows = {}
        tz = timezone.utc if zone == "UTC" else ZoneInfo(zone)
        for pid, p in payments.items():
            created = timestamp(p["created_at"])
            if not origin <= created < end:
                continue
            require(p["status"] in {"COMPLETED", "APPROVED", "PENDING", "CANCELED", "FAILED"},
                    "未知支付状态")
            if p["status"] != "COMPLETED":
                continue
            oid = identifier(p.get("order_id"))
            if oid not in orders:
                order = self.one("order", oid)
                require(order["state"] == "COMPLETED", "订单尚未结算")
                qty = sum((Decimal(line["quantity"]) for line in order.get("line_items", [])), Decimal(0))
                require(qty.is_finite() and qty >= 0 and int(qty) == qty, "仅支持按份计数的菜品")
                orders[oid] = int(qty)
            details = []
            for rid in sorted(set(p.get("refund_ids", [])) | links.get(pid, set())):
                refund = refunds.get(rid) or self.one("refund", rid)
                require(refund["payment_id"] == pid and refund["status"] in
                        {"PENDING", "COMPLETED", "FAILED", "REJECTED"}, "退款关联或状态异常")
                details.append(dict(id=rid, status=refund["status"], amount=cents(refund["amount_money"]),
                                    updated_at=stamp(timestamp(refund["updated_at"]))))
            gross = cents(p["amount_money"])
            done = sum(d["amount"] for d in details if d["status"] == "COMPLETED")
            pending = sum(d["amount"] for d in details if d["status"] == "PENDING")
            actual = cents(p["refunded_money"]) if p.get("refunded_money") else 0
            require(done == actual and done + pending <= gross, "退款与支付尚未对齐，请稍后重试")
            rows[pid] = dict(order_id=oid, payment_id=pid, paid_at=stamp(created),
                             business_date=created.astimezone(tz).date().isoformat(),
                             updated_at=stamp(timestamp(p["updated_at"])), sold=orders[oid],
                             gross_cents=gross, refunded_cents=done, pending_cents=pending,
                             net_cents=gross-done, refunds=details)
        return rows
