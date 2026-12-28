"""15A 隔离 Web：复制固定只读演示数据，单独存储账号和会话。"""
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values

from start_local_workflow import configure

ROOT = Path(__file__).resolve().parents[1]


def prepare(key, password, target):
    source = ROOT / "data/local_workflow.db"
    if not source.is_file() or target.resolve() == source.resolve():
        raise RuntimeError("请检查只读演示库及 15A 数据库路径")
    if not target.exists():
        # 只初始化新库，不复制登录会话或账号。
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
            tables = {name for name, in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "auth_accounts" in tables or "auth_sessions" in tables:
                raise RuntimeError("请选择不含账号表的原始演示快照")
            with target.open("xb"):
                pass
            with closing(sqlite3.connect(target)) as dest:
                src.backup(dest)
    configure(target, auth=True)
    os.environ.update(STOREOPS_SKIP_DOTENV="1", AUTO_SEED="false", DIFY_CHATFLOW_KEY=key,
                      DIFY_CHATFLOW_GRANTS="{}", DIFY_CHATFLOW_DEMO_DAY="2026-12-23")
    from app.auth import provision
    from app.config import settings
    from app.database import init_db, SessionLocal
    from app.services.metrics import get_latest_date
    init_db()
    with SessionLocal() as db:
        if str(get_latest_date(db)) != "2026-12-19":
            raise RuntimeError("15A 需要与 8014 相同的 2026-12-19 演示快照")
        account = provision(db, "demo15a", password, "manager", "S0145", replace=True)
        settings.dify_chatflow_grants = {account.id: "store:S0145"}


def check(target):
    from unittest.mock import patch
    from uuid import uuid4
    import httpx
    from fastapi.testclient import TestClient
    password = secrets.token_urlsafe(18)
    prepare("app-15a-offline", password, target)
    from app.main import app
    cid = str(uuid4())
    calls = []

    def mock(url, **kwargs):
        body = kwargs["json"]
        assert body["inputs"] == dict(role="manager", scope_type="store", scope_value="S0145",
                                     current_date="2026-12-23", data_end="2026-12-19")
        calls.append(body)
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"answer":"模拟回复", "conversation_id":cid})

    with TestClient(app) as c, patch.object(httpx, "post", mock):
        assert c.get("/").is_success
        assert "/api/workflows/chatflow" in c.get("/static/js/views.js").text
        login = c.post("/api/auth/login", json=dict(username="demo15a", password=password))
        c.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        assert c.get("/api/meta").json()["data_end"] == "2026-12-19"
        url = "/api/workflows/chatflow"
        assert c.get(url).json()["available"]
        for query in ("查询S0145在2026年12月17日的营业额", "为什么下降？"):
            assert c.post(url, json=dict(session_id="smoke", query=query)).json()["answer_md"] == "模拟回复"
        assert calls[1]["conversation_id"] == cid
        assert c.post(url, json={"query":"查询S0013营业额"}).status_code == 403
        assert len(calls) == 2
        assert c.post("/api/auth/logout").is_success
    print("15A 离线验证通过：Web 静态资源、登录、S0145、日期、追问、越权拦截。未调用 Dify Cloud。")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        if not __debug__:
            sys.exit("请启用断言")
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            try:
                check(Path(tmp) / "check.db")
            finally:
                if "app.database" in sys.modules:
                    sys.modules["app.database"].engine.dispose()
    else:
        import uvicorn
        if not sys.stdout.isatty() or sys.argv[1:]:
            sys.exit("请在交互式终端启动，避免记录临时密码")
        key = os.getenv("DIFY_CHATFLOW_KEY") or dotenv_values(ROOT / ".env", interpolate=False).get("DIFY_CHATFLOW_KEY")
        if not key or not key.startswith("app-"):
            sys.exit("请配置独立 15A 应用的 DIFY_CHATFLOW_KEY")
        password = secrets.token_urlsafe(18)
        prepare(key, password, ROOT / "data/phase15a.db")
        print("http://127.0.0.1:8016/?mode=chatflow#qa 账号 demo15a 本次密码", password)
        from apscheduler.schedulers.background import BackgroundScheduler
        from app.services.store_notices import configure as configure_notices, tick, HOOKS
        configure_notices(ROOT / ".env.wecom16")
        print("16 · S0145 企微通知", "真实发送，提交前请核对测试群" if HOOKS else "模拟模式")
        worker = BackgroundScheduler()
        worker.add_job(tick, "interval", seconds=15, max_instances=1, coalesce=True)
        worker.start()
        try:
            uvicorn.run("app.main:app", host="127.0.0.1", port=8016, access_log=False)
        finally:
            worker.shutdown()
