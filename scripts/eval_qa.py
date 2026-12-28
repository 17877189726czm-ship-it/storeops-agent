"""Golden 问数评测脚本：量化解析层准确率（意图 + 指标 + 时间 + 过滤 + 阈值条件 + 排序条数）。

用法：
    python scripts/eval_qa.py --mode rule          # 本地规则解析（毫秒级、确定性）
    python scripts/eval_qa.py --mode llm           # 当前大模型网关（Dify 优先，其次通义千问）
    python scripts/eval_qa.py --mode llm --limit 10 --verbose
    python scripts/eval_qa.py --mode rule --min-accuracy 95   # 低于阈值时以非 0 退出（可用于 CI）

输出：
    - 终端：总体/核心字段准确率、解析来源、逐字段准确率、失败明细
    - 文件：eval/reports/eval_{mode}_{timestamp}.json，并覆盖 eval/latest_{mode}.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal  # noqa: E402
from app.services.evaluation import (  # noqa: E402
    FIELD_LABELS,
    evaluate_with_db,
    load_golden_set,
)


def print_report(report: dict, *, verbose: bool = False) -> None:
    print("=" * 72)
    print(f"Golden 问数评测  mode={report['mode']}  共 {report['total']} 条  data_end={report['data_end']}")
    print("=" * 72)
    print(f"总体准确率（全部字段一致）：{report['accuracy']:.1f}%  ({report['passed']}/{report['total']})")
    print(f"核心字段准确率（意图/指标/维度/时间/过滤/条件）：{report['core_accuracy']:.1f}%  ({report['core_passed']}/{report['total']})")
    print(f"平均单条耗时：{report['avg_latency_ms']:.1f} ms")
    print("解析来源：" + "、".join(f"{k}={v}" for k, v in report["providers"].items()))
    if report["fallback_count"]:
        print(f"⚠ 大模型解析失败回退规则 {report['fallback_count']} 条（检查模型网关连通性 / Dify 输出）")
    print("-" * 72)
    print("字段准确率：")
    for field, stat in report["field_accuracy"].items():
        label = FIELD_LABELS.get(field, field)
        print(f"  {label:<6}({field:<10}) {stat['accuracy']:>5.1f}%  ({stat['passed']}/{stat['total']})")
    print("-" * 72)
    if not report["failures"]:
        print("✓ 全部通过，无失败用例")
        return
    print(f"失败明细（{len(report['failures'])} 条）：")
    for fail in report["failures"]:
        print(f"  ✗ [{fail['id']}] {fail['query']}  (来源: {fail['parse_mode']}, {fail['latency_ms']} ms)")
        for field, diff in fail["diffs"].items():
            print(f"      - {FIELD_LABELS.get(field, field)}：{diff}")
        if verbose:
            print("      parsed = " + json.dumps(fail["parsed"], ensure_ascii=False)[:400])


def main() -> int:
    parser = argparse.ArgumentParser(description="门店经营智能体 · Golden 问数评测")
    parser.add_argument("--mode", choices=["rule", "llm"], default="rule", help="解析模式：rule 本地规则 / llm 大模型网关")
    parser.add_argument("--dataset", default=None, help="评测集路径（默认 eval/golden_qa.jsonl）")
    parser.add_argument("--limit", type=int, default=None, help="只评测前 N 条（调试用）")
    parser.add_argument("--out", default=None, help="报告输出路径（默认 eval/reports/）")
    parser.add_argument("--no-save", action="store_true", help="不写入报告文件")
    parser.add_argument("--verbose", action="store_true", help="失败用例同时打印解析结果")
    parser.add_argument("--min-accuracy", type=float, default=0.0, help="总体准确率低于该值时返回非 0 退出码")
    args = parser.parse_args()

    items = load_golden_set(args.dataset)
    if not items:
        print("评测集为空", file=sys.stderr)
        return 2
    if args.limit:
        items = items[: args.limit]

    with SessionLocal() as db:
        report = evaluate_with_db(db, mode=args.mode, path=None if args.dataset is None else args.dataset, limit=args.limit)
    print_report(report, verbose=args.verbose)

    if not args.no_save:
        reports_dir = ROOT / "eval" / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = Path(args.out) if args.out else reports_dir / f"eval_{args.mode}_{stamp}.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        out_path.write_text(payload, encoding="utf-8")
        (ROOT / "eval" / f"latest_{args.mode}.json").write_text(payload, encoding="utf-8")
        print(f"\n报告已保存：{out_path}")

    if report["accuracy"] < args.min_accuracy:
        print(f"\n准确率 {report['accuracy']:.1f}% 低于阈值 {args.min_accuracy:.1f}%", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
