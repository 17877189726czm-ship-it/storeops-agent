"""本机独立三服务演示。退出时关闭所有子进程，不写入 .env 配置的数据库。"""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def start():
    path = ROOT/"data"/"store_ops_http.db"
    path.parent.mkdir(exist_ok=True)
    env = dict(os.environ, DATABASE_URL="sqlite:///"+path.as_posix(), SYNC_ENABLED="true", SYNC_DEMO="true", STOREOPS_SKIP_DOTENV="1",
               POS_URL="http://127.0.0.1:8001", INVENTORY_URL="http://127.0.0.1:8002",
               SYNC_API_KEY=secrets.token_hex(24), REDIS_URL="", SCHEDULER_ENABLED="true",
               WECOM_WEBHOOK_URL="", DIFY_API_KEY="", DASHSCOPE_API_KEY="", PYTHONUTF8="1")
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1",8000))
            web_port = 8000
        except OSError:
            web_port = 8010
    children = []
    try:
        for module,port in [("mock_services.pos.main",8001),("mock_services.inventory.main",8002),("app.main",web_port)]:
            child = subprocess.Popen([sys.executable,"-u","-m","uvicorn",module+":app","--host","127.0.0.1",
                                      "--port",str(port),"--no-access-log"],cwd=ROOT,env=env)
            children.append(child)
            if port == web_port:
                print(f"首次全量同步需要一些时间，启动后访问 http://127.0.0.1:{port}/?mode=local#qa",flush=True)
                break
            for _ in range(100):
                if child.poll() is not None:
                    raise RuntimeError(f"{port} 服务启动失败，请检查端口占用")
                try:
                    r = httpx.get(f"http://127.0.0.1:{port}/health",trust_env=False,timeout=1)
                    if r.is_success:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError("服务未就绪")
        while all(c.poll() is None for c in children):
            time.sleep(1)
        raise RuntimeError("服务退出，请查看上方异常")
    except KeyboardInterrupt:
        pass
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
            child.wait()


if __name__ == "__main__":
    start()
