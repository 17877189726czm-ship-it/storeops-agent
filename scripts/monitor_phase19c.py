"""19C 本机服务监控。默认单次，--watch 持续巡检，--demo 演练不访问服务。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path
import sys
import time

import httpx
import pymysql

if __package__:
    from .check_phase17d import data_check, gateway_check, tunnel_check, web_check
else:
    from check_phase17d import data_check, gateway_check, tunnel_check, web_check

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/phase19c"
SERVICES = {
    "Web 8017": ("登录保护与匿名访问限制", "检查 17C 主终端及登录保护。"),
    "MySQL 13317": ("MySQL 8 握手与只读指标查询", "检查本机数据库、只读账号与日指标表。"),
    "Redis 16380": ("匿名 PING 要求认证", "检查 WSL Redis 端口及认证配置。"),
    "网关 8018": ("匿名健康请求被拒绝", "检查网关终端及工具鉴权配置。"),
    "ngrok 4040": ("本机 HTTPS 映射至 8018", "核对隧道状态和 --phase17c 参数，排除旧 8014 映射。"),
}
LABELS = {"ok":"正常", "pending":"待确认", "alert":"告警", "recovering":"恢复确认中"}
INTERVAL = 30
GAP = 90


def mysql_probe():
    password = json.loads((ROOT/"data/phase17c/credentials.json").read_bytes())["read17c"]
    with pymysql.connect(host="127.0.0.1", port=13317, user="read17c", password=password,
                         database="storeops17c", connect_timeout=3, read_timeout=3, write_timeout=3) as db:
        # 复用已认证的握手，避免高频探测产生额外的半开连接。
        if not db.get_server_info().startswith("8."):
            raise ValueError("version")
        with db.cursor() as cur:
            cur.execute("SELECT 1 FROM daily_metrics LIMIT 1")
            if cur.fetchone() != (1,):
                raise ValueError("empty")


def measure(fn, *args):
    start = time.monotonic()
    try:
        fn(*args)
        ok = True
    except Exception:
        # 驱动或 HTTP 异常可能带有连接信息，禁止写出异常原文。
        ok = False
    return {"ok":ok, "ms":round((time.monotonic()-start)*1000)}


def probe():
    with httpx.Client(timeout=3, trust_env=False, follow_redirects=False) as client, ThreadPoolExecutor(5) as pool:
        jobs = [(web_check,client), (mysql_probe,), (data_check,16380),
                (gateway_check,client), (tunnel_check,client)]
        futures = {name:pool.submit(measure,*args) for name,args in zip(SERVICES,jobs,strict=True)}
        return {name:job.result() for name,job in futures.items()}


def advance(previous, checks, now):
    """间隔过长重置连续计数，已经确认的故障保留至两次成功。"""
    fresh = 0 <= now - previous.get("time", 0) <= GAP
    rows, changes = {}, []
    for name in SERVICES:
        sample = checks[name]
        old = previous.get("rows",{}).get(name,{})
        active = old.get("state") in ("alert","recovering")
        count = old.get("count",0)+1 if fresh and old.get("ok") == sample["ok"] else 1
        if sample["ok"]:
            state = "recovering" if active and count < 2 else "ok"
        else:
            state = "alert" if active or count >= 2 else "pending"
        rows[name] = dict(ok=sample["ok"], ms=sample["ms"], state=state, count=count)
        if (active and state == "ok") or (not active and state == "alert"):
            changes.append(dict(time=now, name=name, kind="恢复" if active else "告警"))
    return dict(time=now, rows=rows, events=(previous.get("events",[])+changes)[-100:]), changes


def stamp(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def dashboard(state, mode):
    cards = []
    for name, (label, tip) in SERVICES.items():
        r = state["rows"][name]
        status = r["state"]
        result = "成功" if r["ok"] else "失败"
        cards.append(f"""<article><div><strong>{name}</strong><b class="{status}">{LABELS[status]}</b></div>
        <p>{label}</p><small>连续{result} {int(r['count'])} 次 · 本轮 {int(r['ms'])} ms</small>
        {f'<p>{tip}</p>' if status != 'ok' else ''}</article>""")
    events = "".join(f"<li>{stamp(e['time'])}　{escape(e['name'])}　{escape(e['kind'])}</li>"
                     for e in reversed(state["events"][-10:]))
    title = {"watch":"持续监控", "once":"单次快照", "demo":"模拟演练 · 非实际状态"}[mode]
    live = ""
    if mode == "watch":
        live = f"""<script>
        function checkAge() {{
          if (Date.now()/1000 - {int(state['time'])} > {GAP}) {{
            document.querySelector('h1').textContent='监控数据已过期，请检查巡检终端';
            document.querySelector('main').hidden=true;
          }}
        }}
        checkAge();setInterval(checkAge,1000);setTimeout(()=>location.reload(),15000);
        </script>"""
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>19C · 服务健康监控</title><style>
    body{{margin:5vh auto;padding:0 5%;max-width:980px;background:#f3f6fb;color:#172747;font:16px/1.65 system-ui}}
    section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:16px}}
    article,ul{{background:white;border:1px solid #dce4ee;border-radius:14px;padding:20px}}
    div{{display:flex;justify-content:space-between}}small,p{{color:#495d79}}ul{{list-style:none}}
    .ok{{color:#067654}}.alert{{color:#b32624}}.pending,.recovering{{color:#965000}}
    </style><body><small>STOREOPS / 19C · {title}</small><h1>服务健康监控</h1>
    <p>采样时间 {stamp(state['time'])} · 连续两次失败告警，连续两次成功恢复</p>
    <main><section>{''.join(cards)}</section></main>
    <h2>最近告警与恢复</h2><ul>{events or '<li>暂无事件</li>'}</ul>
    <small>仅检查本机服务，未验证公网、模型及端到端业务。持续监控页面每 15 秒刷新。</small>
    {live}</body></html>"""


@contextmanager
def exclusive(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/"monitor.lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def save(path, content):
    tmp = path.with_suffix(path.suffix+".tmp")
    tmp.write_text(content,encoding="utf8")
    tmp.replace(path)


def record(folder, previous, checks, now, mode):
    state, events = advance(previous,checks,now)
    save(folder/"status.json",json.dumps(state,ensure_ascii=False,indent=2))
    save(folder/"index.html",dashboard(state,mode))
    print(stamp(now)," | ".join(f"{name} {LABELS[row['state']]}" for name,row in state["rows"].items()),flush=True)
    for event in events:
        name = event["name"]
        print("【"+event["kind"]+"】",name,SERVICES[name][1] if event["kind"]=="告警" else "连续两次检查通过",flush=True)
    return state


def watch_locked(folder, mode, stop=None):
    """调用者持有目录锁。支持由服务管理器中断巡检间隔。"""
    path = folder/"status.json"
    state = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    while stop is None or not stop.is_set():
        checks = probe()
        state = record(folder,state,checks,int(time.time()),mode)
        if mode == "once":
            return int(any(r["state"]!="ok" for r in state["rows"].values()))
        if stop is None:
            time.sleep(INTERVAL)
        else:
            stop.wait(INTERVAL)
    return 0


def run(mode, folder=OUT):
    demo = mode == "demo"
    folder = folder/"demo" if demo else folder
    with exclusive(folder):
        print(folder/"index.html",flush=True)
        if demo:
            print("模拟演练，不访问实际服务")
            state = {}
            for i,ok in enumerate((True,False,False,False,True,True)):
                checks = {name:dict(ok=ok or name!="网关 8018",ms=1) for name in SERVICES}
                state = record(folder,state,checks,int(time.time())-(5-i)*INTERVAL,mode)
            return 0
        return watch_locked(folder, mode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for mode in ("once","watch","demo"):
        group.add_argument("--"+mode,action="store_const",const=mode,dest="mode")
    try:
        sys.exit(run(parser.parse_args().mode or "once"))
    except KeyboardInterrupt:
        print("已停止监控，业务服务保持运行。")
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit("监控未完成，请检查是否已有监控进程、目录权限及状态文件。")
