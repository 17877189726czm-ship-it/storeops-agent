"""19D 综合验收，业务请求使用离线演示库，线上仅探测本机端口。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import json
import math
import os
import re
import subprocess
import sys
import time

if __package__:
    from . import monitor_phase19c as mon
else:
    import monitor_phase19c as mon

ROOT = mon.ROOT
ARCHIVE = ROOT / "backups/dify/17D/ce4540da84e0"
DIGEST = "d3910be213de920247713545f7e2af37a11c92398f62bcb536679fca17067633"


def heartbeat(state, now):
    if not 0 <= now - state["time"] <= mon.GAP:
        return False
    rows = state["rows"]
    return set(rows) == set(mon.SERVICES) and all(
        r["ok"] is True and r["state"] == "ok" for r in rows.values())


def observe(rounds):
    start = time.monotonic()
    samples = {name:[] for name in mon.SERVICES}
    beats, invalid = [], 0
    for i in range(rounds):
        if i:
            time.sleep(5)
        checks = mon.probe()
        for name in samples:
            sample = checks.get(name)
            if sample and sample["ok"]:
                samples[name].append(sample["ms"])
        try:
            state = json.loads((mon.OUT/"status.json").read_text(encoding="utf8"))
            if not heartbeat(state, time.time()) or (beats and state["time"] < beats[-1]):
                invalid += 1
            elif not beats or state["time"] != beats[-1]:
                beats.append(state["time"])
        except (OSError, ValueError, KeyError, TypeError):
            invalid += 1
    services = {}
    for name, values in samples.items():
        values.sort()
        services[name] = dict(success=len(values), failed=rounds-len(values),
                              p95_ms=values[math.ceil(.95*len(values))-1] if values else None,
                              max_ms=max(values,default=None))
    return dict(ok=not invalid and len(beats)>=3 and all(len(v)==rounds for v in samples.values()),
                rounds=rounds, seconds=round(time.monotonic()-start,1), services=services,
                heartbeat_times=[mon.stamp(t) for t in beats],invalid_heartbeat_samples=invalid)


def drill():
    # 独立内存状态，不覆盖 19C 快照及历史。
    results = {}
    for target in mon.SERVICES:
        state = {}
        for i,ok in enumerate((True,False,True,False,False,False,True,False,True,True)):
            checks = {name:dict(ok=ok or name!=target,ms=1) for name in mon.SERVICES}
            state,_ = mon.advance(state,checks,1000+i*mon.INTERVAL)
        results[target] = ([(e["name"],e["kind"]) for e in state["events"]] ==
                           [(target,"告警"),(target,"恢复")] and
                           all(r["state"]=="ok" for r in state["rows"].values()))
    return dict(ok=all(results.values()),services=results)


def archive():
    from check_phase17d import package_check
    package, = ARCHIVE.glob("*.ifpkg")
    if sha256(package.read_bytes()).hexdigest()!=DIGEST:
        return dict(ok=False, reason="17D 归档摘要不一致")
    return dict(ok=True, detail=package_check(package))


def offline(script, *args):
    run = subprocess.run([sys.executable,str(ROOT/"scripts"/script),*args],cwd=ROOT,
                         env=dict(os.environ,STOREOPS_SKIP_DOTENV="1",PYTHONUTF8="1"),
                         stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=300)
    return run.returncode,run.stdout.decode("utf8",errors="replace")


def regression():
    code, log = offline("check_dify_15i.py")
    python = re.search(r"(\d+) passed in ",log)
    node = re.search(r"(?m)^.*?\bpass (\d+)\s*$",log)
    return dict(ok=code==0,exit_code=code,python_passed=int(python[1]) if python else None,
                node_passed=int(node[1]) if node else None)


def quality(folder):
    path = folder/"quality.json"
    code,_ = offline("eval_phase18.py","--baseline","eval/phase18_baseline.json","--out",str(path))
    report = json.loads(path.read_text(encoding="utf8"))
    metrics = report["metrics"]
    return dict(ok=code==0 and len(metrics)>=8 and all(m["passed"]==m["total"]>0 for m in metrics.values()),
                metrics=metrics, retrieval_digest=report["retrieval"]["digest"])


def checked(label, fn, *args):
    try:
        result = fn(*args)
    except Exception as exc:
        result = dict(ok=False,error=type(exc).__name__)
    print("PASS" if result["ok"] else "FAIL",label,result,flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds",type=int,default=14,help="每轮间隔 5 秒，至少 14 轮")
    args = parser.parse_args()
    if args.rounds<14:
        parser.error("至少 14 轮")
    folder = ROOT/"eval/reports"/datetime.now().strftime("19D_%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    print("报告目录",folder,flush=True)
    results = {}
    with ThreadPoolExecutor(1) as pool:
        live = pool.submit(checked,"本机探测与监控心跳",observe,args.rounds)
        results["recovery"] = checked("故障恢复演练",drill)
        results["archive"] = checked("17D 脱敏归档",archive)
        results["quality"] = checked("18 阶段离线评测",quality,folder)
        results["regression"] = checked("全量回归",regression)
        results["monitor"] = live.result()
    passed = all(r["ok"] for r in results.values())
    (folder/"report.json").write_text(json.dumps(dict(ok=passed,checks=results),
                                       ensure_ascii=False,indent=2),encoding="utf8")
    return int(not passed)


if __name__=="__main__":
    sys.exit(main())
