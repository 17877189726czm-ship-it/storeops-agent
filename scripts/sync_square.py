"""Read the verified phase 4 batch from Square Sandbox into the application's database."""
import argparse
import getpass
import json
import re
import sys
from pathlib import Path

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.square_sales import ROOT, BATCH, MENU, key, plan
from scripts.seed_square_sandbox import request, counts, catalog


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def manifest(path, loc):
    state = json.loads(path.read_text(encoding="utf8"))
    ids = state["variations"]
    require(state["location"] == loc and set(ids) == set(MENU) and len(set(ids.values())) == len(MENU)
            and state["batch"] == key([loc, BATCH, ids, list(plan())]), "门店、菜单或批次不匹配")
    wanted = {f"{ref}/{kind}" for ref, _, _, back in plan()
              for kind in (("order", "payment", "refund") if back else ("order", "payment"))}
    links = state["ids"]
    require(set(links) == wanted and len(set(links.values())) == len(wanted)
            and all(re.fullmatch(r"[A-Za-z0-9_-]{1,192}", v) for v in links.values()),
            "交易 ID 不完整或重复")
    result = state["result"]
    require(not result["issues"] and result["pending_cents"] == 0, "请先完成第四阶段只读核对")
    return state


def fetch(client, state):
    from app.services.square_snapshot import snapshot, transaction
    loc = state["location"]
    site = next((s for s in request(client, "/locations")["locations"] if s["id"] == loc), None)
    require(site is not None, "沙箱门店不存在")
    ids = catalog(client, loc)
    require(ids == state["variations"], "Square 商品目录与已验收批次不符")
    skus = {vid: sku for sku, vid in ids.items()}

    def get(ref, kind):
        rid = state["ids"][f"{ref}/{kind}"]
        obj = request(client, f"/{kind}s/{rid}")[kind]
        require(obj["id"] == rid, "Square 返回了不同的交易 ID")
        return obj

    rows = []
    for ref, basket, total, back in plan():
        row = transaction(site, ref, get(ref, "order"), get(ref, "payment"),
                          get(ref, "refund") if back else None, skus)
        require(row["items"] == basket and row["gross_cents"] == total
                and row["refunded_cents"] == back, f"{ref} 与原批次不符")
        rows.append(row)
    stock = counts(client, loc, ids)
    require(set(stock) == set(skus), "缺少门店库存记录")
    inventory = {}
    for sku, vid in ids.items():
        qty = stock[vid]
        require(qty.is_finite() and qty == int(qty), "库存份数异常")
        inventory[sku] = dict(name=MENU[sku][0], variation_id=vid, on_hand=int(qty))
    data = snapshot(site, BATCH, rows, inventory)
    require(all(state["result"][k] == v for k, v in data["summary"].items()),
            "Square 回读汇总与已验收结果不符")
    return data


def persist(engine, data):
    from app.services.square_snapshot import SquareSnapshot, store
    from sqlalchemy.orm import Session
    SquareSnapshot.__table__.create(engine, checkfirst=True)
    with Session(engine) as db, db.begin():
        store(db, data)
        db.expire_all()
        record = db.get(SquareSnapshot, (data["location_id"], BATCH))
        require(record is not None and record.payload == data, "落库校验失败，已回滚")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--location", required=True)
    parser.add_argument("--verify-local", action="store_true", help="仅检查第四阶段的本地记录")
    args = parser.parse_args()
    loc = args.location
    require(loc.isalnum() and len(loc) <= 64, "门店 ID 不合法")
    state = manifest(ROOT / f"{BATCH}-{loc}.json", loc)
    print(f"第四阶段批次已识别，{len(state['ids'])} 个交易 ID。")
    if args.verify_local:
        print("仅检查了本地文件，未联网、未写库。")
        return
    from app.database import engine
    from app.config import settings
    require(sys.stdin.isatty(), "请在交互式终端中运行")
    print(f"目标数据库 {settings.data_backend}，仅写入 square_sandbox_snapshots。")
    token = getpass.getpass("Square 沙盒访问令牌（输入不显示）：").strip()
    require(token and token.isascii() and token.isprintable(), "令牌格式异常")
    with httpx.Client(headers={"Authorization": "Bearer " + token, "Square-Version": "2025-01-23"},
                      timeout=30, follow_redirects=False) as client:
        data = fetch(client, state)
    persist(engine, data)
    m = data["summary"]
    print(f"同步及落库核验通过：{m['paid_orders']} 笔支付，售出 {m['sold']} 份，"
          f"USD 收款 {m['gross_cents']/100:.2f}，已退 {m['refunded_cents']/100:.2f}，净额 {m['net_cents']/100:.2f}。")
    print(f"当前库存 {sum(i['on_hand'] for i in data['inventory'].values())} 份，"
          f"支付日 {', '.join(data['daily'])}（{data['timezone']}）。")
    print(f"同库应用的查询路径 /api/sync/square/{loc}/{BATCH}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, httpx.HTTPError) as exc:
        msg = str(exc) if type(exc) is ValueError and not str(exc).isascii() else type(exc).__name__
        sys.exit(f"同步未完成，请核对批次文件和接口字段：{msg}")
    except Exception as exc:
        sys.exit(f"同步未完成，请检查应用配置或数据库连接（{type(exc).__name__}）。")
