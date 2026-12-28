"""17C：本机 MySQL、Redis、Web 与只读网关。默认不使用云端密钥。"""
import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from time import sleep

from dotenv import dotenv_values
import httpx
from sqlalchemy import create_engine, select, func

from phase17c_data import ROOT, HOST, DB, check_ports, mysql, redis_server
from start_local_workflow import configure

TABLES = dict(stores=240, daily_metrics=20160, inventory_items=1680, diagnosis_records=64,
              diagnosis_rules=6, knowledge_docs=9)


def migrate(admin):
    from app.database import Base, engine, init_db
    from app.models import DailyMetric
    from datetime import date
    if engine.url.database != DB or engine.url.port != 13317 or engine.url.host != HOST:
        raise RuntimeError("拒绝操作非 17C 实例")
    init_db()
    source = create_engine("sqlite:///" + (ROOT / "data/local_workflow.db").as_uri() + "?mode=ro&uri=true")
    try:
        with source.connect() as src, engine.begin() as dst:
            def counts(conn):
                return {name: conn.scalar(select(func.count()).select_from(Base.metadata.tables[name]))
                        for name in TABLES}
            existing = counts(dst)
            if not any(existing.values()):
                if counts(src) != TABLES:
                    raise RuntimeError("原始快照行数不匹配")
                for name in TABLES:
                    table = Base.metadata.tables[name]
                    for batch in src.execute(select(table)).mappings().partitions(500):
                        dst.execute(table.insert(), [dict(row) for row in batch])
            actual = counts(dst)
            # 手动诊断会增删记录，重启时不得覆盖店长的处置结果。
            if any(actual[name] != n for name,n in TABLES.items()
                   if name != "diagnosis_records" or not any(existing.values())):
                raise RuntimeError("17C 数据不完整，拒绝覆盖")
            stmt = select(DailyMetric.store_id, DailyMetric.biz_date, DailyMetric.revenue,
                          DailyMetric.orders, DailyMetric.traffic, DailyMetric.waste_cost
                          ).order_by(DailyMetric.store_id, DailyMetric.biz_date)
            if (src.execute(stmt).all() != dst.execute(stmt).all()
                    or dst.scalar(select(func.max(DailyMetric.biz_date))) != date(2026, 12, 19)):
                raise RuntimeError("门店日指标或截止日期不一致")
        print("17C 快照验证完成", actual, flush=True)
    finally:
        source.dispose()
    with admin.cursor() as cur:
        for name in (*TABLES, "hourly_metrics", "schedule_advices"):
            cur.execute(f"GRANT SELECT ON {DB}.{name} TO 'read17c'@'127.0.0.1'")


def identity():
    # 保留外部用户标识，不复制密码、会话或历史对话。
    path = ROOT / "data/phase15a.db"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        row = db.execute("SELECT id FROM auth_accounts WHERE username='demo15a' AND enabled=1 "
                         "AND role='manager' AND scope_value='S0145'").fetchone()
    if not row or len(row[0]) != 24:
        raise RuntimeError("请核对原 15A 店长绑定")
    return row[0]


def setup_user(password, check):
    from app.auth import provision
    from app.config import settings
    from app.database import SessionLocal
    from app.models import Account
    name = "check17c" if check else "demo15a"
    with SessionLocal() as db:
        if not check:
            uid = identity()
            account = db.scalar(select(Account).filter_by(username=name))
            if account and account.id != uid:
                raise RuntimeError("已有账号标识不同，拒绝修改")
            if not account:
                db.add(Account(id=uid, username=name, password_hash="", role="manager",
                               scope_value="S0145", enabled=False))
                db.flush()
        account = provision(db, name, password, "manager", "S0145", replace=True)
        settings.dify_chatflow_grants = {account.id: "store:S0145"}
        return account.id


def gateway_config(cloud):
    key = secrets.token_hex(32)
    users = {"check17c": "store:S0145"}
    config = {}
    if cloud:
        config = dotenv_values(ROOT / ".env.dify-strict", interpolate=False)
        key = config.get("WORKFLOW_TOOLS_KEY") or ""
        users = {k:v for k,v in json.loads(config.get("WORKFLOW_DIFY_USERS") or "{}").items()
                 if v == "store:S0145"}
        if len(key) < 32 or not users or any(
            key == dotenv_values(ROOT / f, interpolate=False).get("WORKFLOW_TOOLS_KEY")
            for f in (".env", ".env.dify-health", ".env.dify-metrics")):
            raise RuntimeError("请检查 14E 独立令牌及 S0145 用户映射")
    return key, users, config


@contextmanager
def gateway(reader, cloud):
    key, users, config = gateway_config(cloud)
    env = dict(os.environ, MYSQL_USER="read17c", MYSQL_PASSWORD=reader, REDIS_URL="",
               DIFY_CHATFLOW_KEY="", WORKFLOW_TOOLS_KEY=key, WORKFLOW_DIFY_USERS=json.dumps(users),
               WORKFLOW_SCOPE="region:华东", DIFY_BASE_URL="https://api.dify.ai/v1",
               WORKFLOW_DATASET_KEY=config.get("WORKFLOW_DATASET_KEY") or "",
               WORKFLOW_DATASET_ID=config.get("WORKFLOW_DATASET_ID") or "")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.dify_strict_gateway:app",
                             "--host", HOST, "--port", "8018", "--no-access-log"],
                            env=env, cwd=ROOT)
    try:
        with httpx.Client(base_url="http://127.0.0.1:8018/api/tools/", trust_env=False,
                          headers={"Authorization":"Bearer "+key, "X-Dify-User":next(iter(users))}) as client:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("网关启动失败")
                try:
                    client.get("health").raise_for_status()
                    break
                except httpx.ConnectError:
                    sleep(.2)
            else:
                raise RuntimeError("网关超时")
            yield client
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def main(argv=None, *, serve=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysqld", type=Path, default=Path("D:/musql/bin/mysqld.exe"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--cloud", action="store_true")
    args = parser.parse_args(argv)
    if not args.check and not sys.stdout.isatty():
        sys.exit("请在交互终端启动以保护临时密码")
    if not __debug__:
        sys.exit("请启用 Python 断言")
    check_ports(13317, 16380, 8017, 8018)
    configure(ROOT / "data/unused.db", auth=True)
    key = "app-check17c" if args.check else ""
    if args.cloud:
        key = dotenv_values(ROOT / ".env", interpolate=False).get("DIFY_CHATFLOW_KEY") or ""
        if not key.startswith("app-"):
            sys.exit("请配置 15A 专用 DIFY_CHATFLOW_KEY")
    os.environ.update(STOREOPS_SKIP_DOTENV="1", AUTO_SEED="false", DIFY_CHATFLOW_KEY=key,
                      WORKFLOW_DIFY_USERS="{}", DIFY_CHATFLOW_GRANTS="{}", DIFY_CHATFLOW_DEMO_DAY="2026-12-23")
    with redis_server() as redis_client, mysql(args.mysqld) as (admin, reader):
        from app.cache import cache
        from app.database import engine
        if cache.backend != "redis":
            raise RuntimeError("未连接 Redis，拒绝静默降级启动")
        try:
            migrate(admin)
            password = secrets.token_urlsafe(18)
            uid = setup_user(password, args.check)
            with gateway(reader, args.cloud) as client:
                if args.check:
                    from check_phase17c import verify
                    verify(client, password, uid, redis_client)
                else:
                    import uvicorn
                    from apscheduler.schedulers.background import BackgroundScheduler
                    from app.services.store_notices import tick
                    print("http://127.0.0.1:8017/" + ("?mode=chatflow" if args.cloud else "") +
                          "#qa 账号 demo15a 本次密码", password)
                    print("MySQL + Redis · 企微模拟 · 网关 8018 · Ctrl+C 退出")
                    worker = BackgroundScheduler()
                    worker.add_job(tick, "interval", seconds=15, max_instances=1, coalesce=True)
                    worker.start()
                    try:
                        if serve is None:
                            uvicorn.run("app.main:app", host=HOST, port=8017, access_log=False)
                        else:
                            serve(uvicorn.Server(uvicorn.Config("app.main:app", host=HOST, port=8017,
                                                               access_log=False)))
                    finally:
                        worker.shutdown()
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()

