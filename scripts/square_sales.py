"""One fixed, resumable Square Sandbox sales batch. All money is in USD cents."""
import argparse
import getpass
import json
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

import httpx

if __package__:
    from .seed_square_sandbox import MENU, catalog, counts, key, request
else:
    from seed_square_sandbox import MENU, catalog, counts, key, request

# A partial goodwill refund, then a full refund. Neither requests a physical return.
CASES = [
    ({"101": 1, "203": 2, "301": 1}, 0),
    ({"102": 1, "105": 1, "203": 2}, 0),
    ({"103": 1, "106": 1, "203": 1, "303": 1}, 0),
    ({"104": 1, "105": 1, "302": 2}, 0),
    ({"201": 2, "301": 1}, 399),
    ({"202": 1, "303": 1}, 1598),
]
BATCH = "storeops-s04-v1"
ROOT = Path(__file__).resolve().parents[1] / "data" / "square"


def money(cents):
    return {"amount": cents, "currency": "USD"}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def plan():
    for i, (basket, refund) in enumerate(CASES, 1):
        items = {"SO3-" + code: qty for code, qty in basket.items()}
        total = sum(MENU[sku][1] * qty for sku, qty in items.items())
        require(0 <= refund <= total, "退款计划金额错误")
        yield f"{BATCH}-{i:02}", items, total, refund


def save(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def run(client, loc, path, check_only=False):
    site = next((s for s in request(client, "/locations")["locations"] if s["id"] == loc), None)
    require(site and (site["country"], site["currency"], site["status"]) == ("US", "USD", "ACTIVE"),
            "指定门店不匹配或未启用。")
    ids = catalog(client, loc)
    require(set(ids) == set(MENU) and len(set(ids.values())) == len(MENU), "请先核对 12 款菜品。")
    batch = key([loc, BATCH, ids, list(plan())])
    if path.exists():
        state = json.loads(path.read_text(encoding="utf8"))
        require(state["batch"] == batch, "门店、商品或批次计划发生变化，停止执行。")
    else:
        require(not check_only, "没有找到本地批次记录。")
        initial = counts(client, loc, ids)
        require(all(initial.get(ids[s]) == MENU[s][2] for s in MENU),
                "期初库存与第三阶段不一致，停止新建批次，请勿重置库存。")
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {"batch": batch, "location": loc, "ids": {}, "variations": ids}
        save(path, state)

    def submit(ref, resource, payload):
        name = ref + "/" + resource
        if name not in state["ids"]:
            require(not check_only, f"{name} 尚未创建，当前为只读核对。")
            body = dict(payload, idempotency_key=key([loc, name]))
            data = request(client, "/" + resource + "s", body)[resource]
            state["ids"][name] = data["id"]
            save(path, state)
        return state["ids"][name]

    def read(resource, rid):
        return request(client, f"/{resource}s/{rid}")[resource]

    gross = refunded = pending = 0
    sold = Counter()
    issues = []
    for ref, basket, total, back in plan():
        lines = [{"catalog_object_id": ids[s], "quantity": str(q)} for s, q in basket.items()]
        oid = submit(ref, "order", {"order": {"location_id": loc, "reference_id": ref,
                                             "line_items": lines}})
        order = read("order", oid)
        actual = Counter()
        for row in order["line_items"]:
            actual[row["catalog_object_id"]] += Decimal(row["quantity"])
        require(order["location_id"] == loc and order.get("reference_id") == ref
                and actual == {ids[s]: q for s, q in basket.items()}
                and order["total_money"] == money(total) and order["state"] in ("OPEN", "COMPLETED"),
                f"{ref} 订单明细、金额或状态异常，停止。")
        pid = submit(ref, "payment", {"source_id": "cnon:card-nonce-ok", "order_id": oid,
                                      "amount_money": money(total), "autocomplete": True,
                                      "location_id": loc, "reference_id": ref})
        payment = read("payment", pid)
        require(payment["location_id"] == loc and payment["order_id"] == oid
                and payment["amount_money"] == money(total) and payment["status"] == "COMPLETED",
                f"{ref} 支付未核实，状态 {payment.get('status')}，稍后重跑同一命令。")
        if order["state"] != "COMPLETED":
            order = read("order", oid)
        require(order["state"] == "COMPLETED", f"{ref} 订单未完成，稍后重跑同一命令。")
        gross += total
        sold.update(basket)
        status = "无退款"
        if back:
            rid = submit(ref, "refund", {"payment_id": pid, "amount_money": money(back),
                                         "reason": "StoreOps sandbox " + ref})
            refund = read("refund", rid)
            require(refund["payment_id"] == pid and refund["amount_money"] == money(back),
                    f"{ref} 退款关联或金额异常。")
            status = refund["status"]
            if status == "COMPLETED":
                refunded += back
                payment = read("payment", pid)
            elif status == "PENDING":
                pending += back
                issues.append(f"{ref} 退款处理中")
            else:
                issues.append(f"{ref} 退款状态 {status}")
        if status in ("COMPLETED", "无退款") and payment.get("refunded_money", money(0)) != money(back):
            issues.append(f"{ref} 支付侧累计退款与计划不符")
        print(f"{ref} 已支付 USD {total/100:.2f}，退款计划 {back/100:.2f}，{status}", flush=True)

    for delay in (0, 2, 4):
        if delay:
            time.sleep(delay)
        stock = counts(client, loc, ids)
        diff = {s: (MENU[s][2] - sold[s], stock.get(ids[s])) for s in MENU
                if stock.get(ids[s]) != MENU[s][2] - sold[s]}
        if not diff:
            break
    for sku, (expected, observed) in diff.items():
        issues.append(f"{sku} 预计剩余 {expected}，回读 {observed}")
    result = {"paid_orders": len(CASES), "gross_cents": gross, "refunded_cents": refunded,
              "pending_cents": pending, "net_cents": gross - refunded, "sold": sum(sold.values()),
              "remaining": {s: str(stock.get(v)) for s, v in ids.items()}, "issues": issues}
    state["result"] = result
    save(path, state)
    print(f"支付 {len(CASES)} 笔，售出 {result['sold']} 份。USD 收款 {gross/100:.2f}，"
          f"已退 {refunded/100:.2f}，待退 {pending/100:.2f}，按已完成退款计算净额 {(gross-refunded)/100:.2f}。")
    print(f"库存匹配 {len(MENU)-len(diff)}/{len(MENU)}，批次记录 {path}")
    for issue in issues:
        print("待核对", issue)
    if not issues:
        print("第四阶段核验通过。")
    return result


def check_refunds(client, loc, path, seconds):
    """Poll only pending refunds. Reconcile once after a transition or timeout."""
    result = run(client, loc, path, check_only=True)
    if not result["pending_cents"] or not seconds:
        return result
    ids = json.loads(path.read_text(encoding="utf8"))["ids"]
    pending = {ref: ids[ref + "/refund"] for ref, _, _, back in plan()
               if back and f"{ref} 退款处理中" in result["issues"]}
    deadline = time.monotonic() + seconds
    while pending:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        print(f"仅查询 {len(pending)} 笔待处理退款，剩余等待约 {left:.0f} 秒。", flush=True)
        time.sleep(min(15, left))
        for ref, rid in list(pending.items()):
            status = request(client, f"/refunds/{rid}")["refund"]["status"]
            if status != "PENDING":
                print(f"{ref} 退款状态 {status}", flush=True)
                del pending[ref]
                if status != "COMPLETED":
                    return run(client, loc, path, check_only=True)
    return run(client, loc, path, check_only=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--check-only", action="store_true", help="仅回读已有交易")
    parser.add_argument("--wait", type=int, default=0, help="只读核对时等待退款的秒数")
    parser.add_argument("--preview", action="store_true", help="离线预览")
    args = parser.parse_args()
    if args.wait < 0 or (args.wait and not args.check_only):
        parser.error("--wait 需要与 --check-only 一起使用，秒数不能为负")
    if args.preview:
        for ref, items, amount, refund in plan():
            print(ref, items, f"USD {amount/100:.2f} / 退款 {refund/100:.2f}")
        sys.exit(0)
    if not args.location.isalnum() or not sys.stdin.isatty():
        sys.exit("请在 PowerShell 交互窗口中提供正确的门店 ID。")
    token = getpass.getpass("请粘贴 Square 沙盒访问令牌（不显示），按回车：").strip()
    if not token or not token.isascii() or not token.isprintable():
        sys.exit("令牌格式异常。")
    try:
        with httpx.Client(headers={"Authorization": "Bearer " + token, "Square-Version": "2025-01-23"},
                          timeout=30, follow_redirects=False) as client:
            path = ROOT / f"{BATCH}-{args.location}.json"
            if args.check_only:
                result = check_refunds(client, args.location, path, args.wait)
            else:
                result = run(client, args.location, path)
            if result["issues"]:
                sys.exit("尚未通过，请稍后使用 --check-only 核对。不要删除批次记录或手工扣库存。")
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError, httpx.HTTPError):
        sys.exit("请求、回读或批次文件异常。请保留批次记录，检查 Square API 日志。")
