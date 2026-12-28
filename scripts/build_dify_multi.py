"""将已有独立节点打包为 Dify 代码框可直接使用的 11B。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "dify"


def build():
    parts = ['"""由 scripts/build_dify_multi.py 生成，复制全文至 11B。"""']
    parts.append((ROOT / "09A_mock_review.py").read_text(encoding="utf-8").split("def daily(")[0])
    for file, name in [
        ("06A_mock_diagnosis", "diagnose"), ("07A_mock_schedule", "schedule"),
        ("07B_parse_schedule", "parse_schedule"), ("08A_mock_inventory", "inventory"),
        ("08B_parse_inventory", "parse_inventory")
    ]:
        code = (ROOT / (file + ".py")).read_text(encoding="utf-8")
        parts.append(code.replace("def main(", f"def {name}(", 1))
    parts.append((ROOT / "multi_steps.txt").read_text(encoding="utf-8"))
    return "\n\n".join(parts)


if __name__ == "__main__":
    (ROOT / "11B_execute.py").write_text(build(), encoding="utf-8")
