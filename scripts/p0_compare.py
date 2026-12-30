"""Run the Dify comparison on generated inputs, using an ephemeral loopback Redis."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def render(rows):
    lines=["| 同题对照 | 问数通过 | Dify 解析 / 解读 | 模型参与且通过（无降级） | 降级 | 中位耗时 | Redis 日报命中 |",
           "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for arm,label in [("rule","规则"),("model","优先模型解析"),("hybrid","混合路由"),("redis","混合路由 + Redis")]:
        part=[r for r in rows if r["arm"]==arm]
        assert sorted(r["item"] for r in part)==list(range(1,9))
        ok=sum(r["correct"] for r in part)
        p=sum(r["parse"]=="dify" for r in part)
        a=sum(r["answer"]=="dify" for r in part)
        used=sum(r["model_success"] for r in part)
        degraded=sum(r["fallback"] for r in part)
        latency=statistics.median(r["ms"] for r in part)
        hits=sum(r["cache"]=="hit" for r in part)
        lines.append(f"| {label} | {ok}/8 | {p} / {a} | {used} | {degraded} | {latency:g} ms | {hits} |")
    return "\n".join(lines)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--env-file",type=Path,required=True)
    args=parser.parse_args()
    env_file=args.env_file.resolve(strict=True)
    name="storeops-p0-"+uuid4().hex[:12]
    docker=["docker","run","-d","--rm","--name",name,"-p","127.0.0.1::6379","redis:7-alpine"]
    cid=subprocess.check_output(docker,text=True).strip()
    try:
        for _ in range(30):
            if subprocess.run(["docker","exec",cid,"redis-cli","ping"],capture_output=True).stdout.strip()==b"PONG":
                break
            time.sleep(.3)
        else:
            raise SystemExit("Redis not ready")
        port=subprocess.check_output(["docker","port",cid,"6379/tcp"],text=True).strip().split(":")[-1]
        env=dict(os.environ,STOREOPS_P0_LIVE="yes",STOREOPS_P0_FILE=str(env_file),PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                 STOREOPS_P0_REDIS=f"redis://127.0.0.1:{int(port)}/0",PYTHONUTF8="1")
        result=subprocess.run([sys.executable,"-m","pytest","-p","no:cacheprovider","-qs","--tb=line","tests/p0_models.py"],cwd=ROOT,env=env)
        if result.returncode:
            raise SystemExit(result.returncode)
        rows=json.loads((ROOT/"eval/reports/p0-live.json").read_text("utf8"))
        table=render(rows)
        print(table)
        # No model responses, credentials, URLs or user data are written to the public report.
        dest=ROOT/"eval/reports/p0-table.md"
        dest.write_text(table+"\n",encoding="utf8")
        print(dest)
    finally:
        subprocess.run(["docker","stop","--timeout","3",cid],check=True)


if __name__=="__main__":
    main()
