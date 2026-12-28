"""通过主服务触发同步，沿用服务器任务锁与接入配置。"""
import argparse
import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8000")
parser.add_argument("--source", choices=["all","pos","inventory"], default="all")
parser.add_argument("--sync-type", choices=["full","incremental","manual"], default="incremental")
for field in ("start-date","end-date","store-id","region"):
    parser.add_argument("--"+field)
options = vars(parser.parse_args())
url = options.pop("url")
res = httpx.post(url+"/api/sync/run",json={k:v for k,v in options.items() if v}, timeout=600,trust_env=False)
print(res.text)
raise SystemExit(0 if res.is_success and all(t["status"]=="success" for t in res.json()["tasks"]) else 1)
