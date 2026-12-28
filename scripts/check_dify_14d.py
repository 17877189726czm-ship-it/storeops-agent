"""14D 只读验收。仅向本机 8013 回放业务请求，报告不包含正文、令牌或门店数据。"""
import json
import math
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256

import httpx
import yaml

from check_dify_14c import ROOT, check
from check_dify_phase14 import run


def audit():
    folder = ROOT / "backups/dify/14C"
    for line in (folder / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines():
        digest, name = line.split("  ")
        assert sha256((folder / name).read_bytes()).hexdigest() == digest
    check(next(folder.glob("*.ifpkg")))
    graph = yaml.safe_load((folder / "app.yaml").read_bytes())["workflow"]["graph"]
    nodes = {n["id"]: n["data"] for n in graph["nodes"]}
    links = {}
    for e in graph["edges"]:
        key = (e["source"], e["sourceHandle"])
        assert key not in links
        links[key] = e["target"]
    same = []
    for i, d in nodes.items():
        if d["type"] not in ("llm", "http-request"):
            continue
        label = d["title"].split("-")[0]
        dest = links[i, "success-branch"]
        if (i, "source") in links:
            assert links[i, "source"] == dest
            same.append(label)
        clear = links[i, "fail-branch"]
        item, = nodes[clear]["items"]
        assert item["variable_selector"] == ["conversation", "biz_memory"]
        assert item["operation"] == "over-write" and item["value"][1] == "blank"
        assert nodes[item["value"][0]]["title"].startswith("12A-")
        reply = nodes[links[clear, "source"]]
        assert reply["type"] == "answer" and "{{" not in reply["answer"]
        if d["type"] == "http-request":
            retry = d["retry_config"]
            assert retry["retry_enabled"] and retry["max_retries"] == 1
            assert retry["retry_interval"] == 1000
            assert d["timeout"] == dict(max_connect_timeout=5, max_write_timeout=5,
                                        max_read_timeout=25 if label in ("13G", "13H") else 15)
    assert len(same) == 9
    return dict(nodes=len(nodes), edges=len(links), same_destination=same)


def capture(client):
    cases = {}
    def remember(r):
        req = r.request
        if req.method == "POST" and r.status_code == 200:
            r.read()
            path = req.url.path.removeprefix("/api/tools/")
            rdata = r.json()
            assert rdata["success"] and rdata["data"]
            cases[(path, req.content)] = rdata
    client.event_hooks["response"].append(remember)
    try:
        run(client)
    finally:
        client.event_hooks["response"].remove(remember)
    assert {k for k, _ in cases} == set("metrics/query metrics/rank metrics/trend metrics/compare diagnosis schedule inventory review multi_task".split())
    return [(path, body, result) for (path, body), result in cases.items()]


def stats(rows):
    times = sorted(ms for _, ms, _ in rows)
    return dict(n=len(rows), errors=dict(Counter(err for _, _, err in rows if err)),
                **{key: round(times[math.ceil(len(times)*q)-1], 2)
                   for key, q in [('p50_ms', .5), ('p95_ms', .95), ('p99_ms', .99), ('max_ms', 1)]})


def bench(client, cases, workers):
    def send(case):
        path, body, expected = case
        start = time.perf_counter()
        try:
            r = client.post(path, content=body, headers={"Content-Type": "application/json"})
            error = str(r.status_code) if r.status_code != 200 else (
                "" if r.json() == expected else "different_result")
        except (httpx.HTTPError, ValueError) as exc:
            error = type(exc).__name__
        return path, (time.perf_counter()-start)*1000, error
    with ThreadPoolExecutor(max_workers=workers) as pool:
        start = time.perf_counter()
        rows = list(pool.map(send, cases * 5))
        elapsed = time.perf_counter()-start
    overall = stats(rows)
    print(workers, overall, flush=True)
    return dict(workers=workers, **overall, seconds=round(elapsed, 3), rps=round(len(rows)/elapsed, 2),
                paths={p: stats([r for r in rows if r[0] == p]) for p in sorted({r[0] for r in rows})})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("验收需要启用断言")
    result = dict(started=datetime.now().astimezone().isoformat(), graph=audit())
    with httpx.Client(base_url="http://127.0.0.1:8013/api/tools/", trust_env=False,
                      follow_redirects=False, timeout=15) as c:
        cases = capture(c)
        result["cases"] = len(cases)
        result["runs"] = [bench(c, cases, w) for w in (1, 4, 12)]
    output = ROOT / "eval/reports/phase14d.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    if any(r["errors"] or r["max_ms"] >= 15000 for r in result["runs"]):
        raise SystemExit("回放有错误或超过 15 秒，请检查报告")
