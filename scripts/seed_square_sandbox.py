"""Seed one Square sandbox location. No production endpoint or token file."""
import argparse
import getpass
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx

BASE = "https://connect.squareupsandbox.com/v2"
# SKU suffix, name, USD cents, opening servings
MENU = {
    "SO3-101": ("宫保鸡丁", 1299, 40),
    "SO3-102": ("鱼香肉丝", 1199, 35),
    "SO3-103": ("麻婆豆腐", 999, 36),
    "SO3-104": ("红烧肉", 1599, 24),
    "SO3-105": ("清炒时蔬", 799, 30),
    "SO3-106": ("番茄炒蛋", 899, 30),
    "SO3-201": ("扬州炒饭", 1099, 45),
    "SO3-202": ("牛肉面", 1299, 28),
    "SO3-203": ("白米饭", 199, 100),
    "SO3-301": ("酸梅汤", 399, 50),
    "SO3-302": ("柠檬茶", 499, 40),
    "SO3-303": ("豆浆", 299, 25),
}


def key(data):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, BASE + json.dumps(data, sort_keys=True)))


def request(client, path, body=None, **params):
    for attempt in range(3):
        try:
            res = client.request("GET" if body is None else "POST", BASE + path,
                                 params=params, json=body)
        except httpx.TransportError:
            if attempt == 2:
                raise RuntimeError("连接沙箱失败，请检查网络后重跑。") from None
        else:
            if res.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                break
        time.sleep(2 ** attempt)
    if not res.is_success:
        raise RuntimeError(f"{path} HTTP {res.status_code}，请核对沙盒令牌与权限。"
                           if res.status_code in (401, 403) else
                           f"{path} HTTP {res.status_code}，请查看 Square API 日志。")
    data = res.json()
    if data.get("errors"):
        raise RuntimeError(f"{path} {data['errors'][0].get('code', 'ERROR')}")
    return data


def pages(client, path, field, body=None, **params):
    seen = set()
    while True:
        data = request(client, path, body, **params)
        yield from data.get(field, [])
        cursor = data.get("cursor")
        if not cursor:
            return
        if cursor in seen:
            raise RuntimeError("分页游标重复，停止操作。")
        seen.add(cursor)
        if body is None:
            params["cursor"] = cursor
        else:
            body = dict(body, cursor=cursor)


def item(sku, loc):
    name, cents, _ = MENU[sku]
    scope = {"present_at_all_locations": False, "present_at_location_ids": [loc]}
    variation = {
        "item_id": "#" + sku, "name": "标准份", "sku": sku, "track_inventory": True,
        "pricing_type": "FIXED_PRICING", "price_money": {"amount": cents, "currency": "USD"},
    }
    return {"type": "ITEM", "id": "#" + sku, **scope, "item_data": {
        "name": name, "description": "StoreOps Sandbox " + sku,
        "variations": [{"type": "ITEM_VARIATION", "id": "#v-" + sku, **scope,
                        "item_variation_data": variation}]}}


def catalog(client, loc):
    result = {}
    names = {v[0] for v in MENU.values()}
    for obj in pages(client, "/catalog/list", "objects", types="ITEM"):
        info = obj["item_data"]
        matched = False
        for var in info.get("variations", []):
            detail = var["item_variation_data"]
            sku = detail.get("sku")
            if sku not in MENU:
                continue
            expected = item(sku, loc)["item_data"]
            if (sku in result or info.get("name") != expected["name"]
                    or info.get("description") != expected["description"]
                    or detail.get("price_money") != expected["variations"][0]["item_variation_data"]["price_money"]
                    or not detail.get("track_inventory") or info.get("is_archived")
                    or loc not in obj.get("present_at_location_ids", [])
                    or loc not in var.get("present_at_location_ids", [])):
                raise RuntimeError(f"{sku} 商品冲突或配置不符，未覆盖。")
            result[sku] = var["id"]
            matched = True
        if not matched and info.get("name") in names:
            raise RuntimeError("已存在同名菜品，停止以免重复创建。")
    return result


def counts(client, loc, ids):
    body = {"catalog_object_ids": list(ids.values()), "location_ids": [loc], "states": ["IN_STOCK"]}
    return {row["catalog_object_id"]: Decimal(row["quantity"])
            for row in pages(client, "/inventory/counts/batch-retrieve", "counts", body)
            if row["location_id"] == loc and row["state"] == "IN_STOCK"}


def seed(client, loc, initialize_zero=False):
    site = next((s for s in request(client, "/locations")["locations"] if s["id"] == loc), None)
    if not site or (site["status"], site["country"], site["currency"]) != ("ACTIVE", "US", "USD"):
        raise RuntimeError("找不到指定的 ACTIVE 美国美元沙箱门店，停止。")
    ids = catalog(client, loc)
    missing = [s for s in MENU if s not in ids]
    if missing:
        batches = [{"objects": [item(s, loc) for s in missing]}]
        request(client, "/catalog/batch-upsert", {"idempotency_key": key(batches), "batches": batches})
        ids = catalog(client, loc)
        if set(ids) != set(MENU):
            raise RuntimeError("目录尚未完整回读，稍后重跑。")
    stock = counts(client, loc, ids)
    pending = [s for s, vid in ids.items() if vid not in stock or
               (stock[vid] == 0 and (s in missing or initialize_zero))]
    if pending:
        check = {"catalog_object_ids": [ids[s] for s in pending], "location_ids": [loc]}
        # Only an empty history or a single initial zero count is safe to seed.
        seen = set()
        for change in pages(client, "/inventory/changes/batch-retrieve", "changes", check):
            pc = change.get("physical_count") or {}
            vid = pc.get("catalog_object_id")
            if (change.get("type") != "PHYSICAL_COUNT" or vid not in check["catalog_object_ids"]
                    or vid in seen or pc.get("location_id") != loc or pc.get("state") != "IN_STOCK"
                    or Decimal(pc.get("quantity", "NaN")) != 0 or stock.get(vid) != 0):
                raise RuntimeError("发现库存变动或无法确认的流水，未写入库存，避免重置。")
            seen.add(vid)
        latest = counts(client, loc, ids)
        if any(latest.get(ids[s]) != stock.get(ids[s]) for s in pending):
            raise RuntimeError("检查期间库存已变化，停止写入，请重新核对。")
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        changes = [{"type": "PHYSICAL_COUNT", "physical_count": {
            "catalog_object_id": ids[s], "location_id": loc, "state": "IN_STOCK",
            "quantity": str(MENU[s][2]), "occurred_at": stamp,
        }} for s in sorted(pending)]
        request(client, "/inventory/changes/batch-create",
                {"idempotency_key": key(changes), "changes": changes})
        for delay in (0, 1, 2, 4):
            time.sleep(delay)
            stock = counts(client, loc, ids)
            if all(stock.get(ids[s]) == MENU[s][2] for s in pending):
                break
        else:
            raise RuntimeError("期初库存回读不一致，请检查 Square 库存流水，脚本不会强制重置。")
    if not all(v in stock for v in ids.values()):
        raise RuntimeError("部分菜品缺少库存记录。")
    for sku, (name, price, _) in MENU.items():
        print(f"{sku}  {name}  USD {price/100:.2f}  当前库存 {stock[ids[sku]]} 份")
    matched = sum(stock[ids[s]] == MENU[s][2] for s in MENU)
    total = sum(stock[v] for v in ids.values())
    print(f"补建菜品 {len(missing)}，初始化库存 {len(pending)}，保留库存 {len(ids)-len(pending)}。")
    print(f"期初库存匹配 {matched}/{len(MENU)}，当前合计 {total} 份。")
    if matched != len(MENU):
        msg = "当前库存与期初目标不同，已有数量未重置。"
        if initialize_zero or not any(stock.values()):
            raise RuntimeError(msg)
        print(msg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--initialize-zero", action="store_true",
                        help="同时补齐既有零库存菜品的期初数量，发现销售或调整流水即停止")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        sys.exit("请在交互式 PowerShell 中执行，避免令牌回显。")
    token = getpass.getpass("请粘贴 Square 沙盒访问令牌（输入不显示），按回车：").strip()
    if not token or not token.isascii() or not token.isprintable():
        sys.exit("令牌格式错误。")
    try:
        with httpx.Client(headers={"Authorization": "Bearer " + token, "Square-Version": "2025-01-23"},
                          timeout=25, follow_redirects=False) as client:
            seed(client, args.location, args.initialize_zero)
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (ValueError, KeyError, TypeError, ArithmeticError, httpx.HTTPError):
        sys.exit("沙箱响应或请求格式异常，停止操作。请查看 Square API 日志。")
