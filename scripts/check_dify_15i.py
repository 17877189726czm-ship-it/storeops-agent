"""第 15 阶段离线验收。只在临时库操作，不读取云端凭据。"""
import argparse
import csv
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from datetime import datetime

from check_dify_15c import ROOT, check


def review(web, base, sid, answer, answers, sent):
    def ask(query):
        answers.append(answer)
        reply = web.post(base, json=dict(sid, query=query)).raise_for_status().json()
        visual = reply["visual"]
        assert visual["store"] == "S0145" and visual["period"] == "2026-12-17"
        revenue = next(m for m in visual["metrics"] if m["key"] == "revenue")
        assert revenue["value"] == 5682.49 and len(revenue["values"]) == 7
        return reply

    def get(path, **params):
        return web.get(base + path, params=params).raise_for_status().json()

    def report(kind):
        res = web.get(base + "/insights.csv", params={"report": kind, "days": 7}).raise_for_status()
        text = res.content.decode("utf-8-sig")
        assert sid["session_id"] not in text and "查询S0145" not in text and "5,682.49" not in text
        return list(csv.DictReader(io.StringIO(text)))

    dated = "查询S0145在2026-12-17的营业额"
    ask(dated)
    original = ask("查询S0145营业额")
    assert original["parsed"]["date_source"] == "history" and sent[-1] == dated
    path = f"{base}/{original['log_id']}"
    web.post(path+"/assessment", json=dict(sid, result="miss", reason="日期错误")).raise_for_status()
    row, = get("/insights/misses", status="pending", reason="日期错误")["items"]
    assert row["dated_query"] == dated and row["query"] == "查询S0145营业额"
    assert get("/insights")["retest_rows"][0]["pass_pct"] is None
    ask(row["dated_query"])
    assert sent[-1] == dated
    for status, expected in (("failed", "0.0"), ("passed", "100.0")):
        web.post(path+"/retest", json={"status": status}).raise_for_status()
        item, = get("/insights/misses", status=status)["items"]
        assert item["log_id"] == original["log_id"]
        usage, retests = report("usage"), report("retests")
        assert len(usage) == 11 and usage[0]["问数命中率(%)"] == "50.0"
        assert usage[0]["未命中·日期错误"] == "1" and usage[0]["采纳"] == "3"
        assert [r["原因"] for r in retests] == ["合计", "日期错误"]
        assert all(r["复测覆盖率(%)"] == "100.0" and r["复测通过率(%)"] == expected for r in retests)
    web.post(path+"/retest", json={"status":"pending"}).raise_for_status()
    assert get("/insights")["retests"]["pending"] == 1
    web.post(path+"/assessment", json=dict(sid, result="clear")).raise_for_status()
    assert get("/insights/misses")["items"] == []
    assert report("retests")[0]["复测覆盖率(%)"] == ""
    assert get("/insights")["total"]["hit_pct"] == 100
    assert web.post(base, json=dict(sid, query="查询S0013营业额")).status_code == 403
    assert len(sent) == 8 and not answers


def integration():
    with TemporaryDirectory() as tmp:
        check(Path(tmp)/"15i.db", followup=review)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="在项目根目录生成带时间戳的验收报告")
    args = parser.parse_args()
    if not __debug__:
        sys.exit("请启用 Python 断言")
    node = shutil.which("node")
    if not node:
        sys.exit("未找到 Node.js，无法运行前端测试")
    env = dict(os.environ, PYTHONUTF8="1", STOREOPS_SKIP_DOTENV="1")
    suites = [
        ("Python 全量回归", [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts=-q", "--tb=short"]),
        ("前端交互回归", [node, "--test", *map(str, sorted((ROOT/"tests").glob("qa_*.test.cjs")))]),
        ("15A 登录、追问与越权拦截", [sys.executable, "scripts/start_dify_web.py", "--check"]),
        ("15B–15H 图表、建议采纳、问数核对、复测、双报表与撤销", None),
    ]
    now = datetime.now()
    lines = ["# 第 15 阶段离线验收", "", f"运行时间 {now:%Y-%m-%d %H:%M:%S}",
             "", "S0145 演示快照，模拟 Dify 传输。未操作浏览器，未验证云端可用性。",
             "", "| 检查组 | 结果 | 耗时（秒） |", "| --- | --- | ---: |"]
    failures = 0
    for label, command in suites:
        print(label, flush=True)
        start = perf_counter()
        try:
            if command:
                subprocess.run(command, cwd=ROOT, env=env, check=True)
            else:
                integration()
        except Exception:
            import traceback
            traceback.print_exc()
            failures += 1
            result = "失败"
        else:
            result = "通过"
        lines.append(f"| {label} | {result} | {perf_counter()-start:.2f} |")
    lines.extend(["", f"共 {len(suites)} 组，失败 {failures} 组。"])
    print("\n".join(lines))
    if args.report:
        path = ROOT / f"acceptance_15i_{now:%Y%m%d_%H%M%S_%f}.md"
        with path.open("x", encoding="utf-8") as stream:
            stream.write("\n".join(lines)+"\n")
        print(path.name)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
