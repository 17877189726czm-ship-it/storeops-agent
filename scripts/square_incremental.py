"""Initial range and incremental read-only synchronization of Square Sandbox."""
import argparse
import getpass
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--location", required=True)
    parser.add_argument("--since", type=instant, help="首次同步起点，默认最近七天，未标时区按 UTC")
    parser.add_argument("--until", type=instant, help="截止时间（不含），默认当前时间")
    parser.add_argument("--verify-replay", action="store_true", help="再次读取末尾窗口，验证重复同步")
    args = parser.parse_args()
    if not args.location.isalnum() or not sys.stdin.isatty():
        sys.exit("请在 PowerShell 窗口输入正确的门店 ID。")
    from app.database import engine
    from app.integrations.square import Sandbox, VERSION
    from app.services.square_ledger import sync
    token = getpass.getpass("Square 沙盒访问令牌（输入不显示）：").strip()
    if not token or not token.isascii() or not token.isprintable():
        sys.exit("令牌格式异常")
    with httpx.Client(headers={"Authorization": "Bearer " + token, "Square-Version": VERSION},
                      timeout=30, follow_redirects=False) as client:
        api = Sandbox(client, args.location)
        result = sync(engine, api, args.since, args.until)
        if args.verify_replay:
            replay = sync(engine, api, until=instant(result["through"]),
                          replay_from=instant(result["recent_runs"][0]["start"]))
            log = replay["recent_runs"][0]
            if log["inserted"] or log["updated"] or replay["daily"] != result["daily"]:
                sys.exit("复查发现上游变化，已同步，请再次核对。")
            print(f"末尾窗口重放通过：无重复写入，逐日汇总一致。历史批次核对 {log['verified']} 笔。")
        s = result["summary"]
        print(f"同步完成 {result['since']} 至 {result['through']}，门店时区 {result['timezone']}。")
        print(f"支付 {s['payments']} 笔，订单 {s['paid_orders']} 笔，售出 {s['sold']} 份。"
              f"USD 收款 {s['gross_cents']/100:.2f}，已退 {s['refunded_cents']/100:.2f}，"
              f"待退 {s['pending_cents']/100:.2f}，净收款 {s['net_cents']/100:.2f}。")
        stock = result["current_inventory"]["balances"]
        print(f"当前库存 {len(stock)} 种，数量合计 {sum(map(Decimal, stock.values()))}。"
              f"请求 {api.calls} 次，重试 {api.retries} 次。")
        print(f"/api/sync/square/{args.location}/ledger")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as exc:
        msg = str(exc) if type(exc) in (ValueError, RuntimeError) and not str(exc).isascii() else type(exc).__name__
        sys.exit(f"同步停止：{msg}。请保留进度并重跑。")
    except Exception as exc:
        sys.exit(f"同步停止（{type(exc).__name__}），请检查数据库和 Square API 日志。")
