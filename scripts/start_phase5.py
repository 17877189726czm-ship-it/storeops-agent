"""独立演示库，随机登录密码仅显示在本机交互终端。"""
import os
from pathlib import Path
import secrets
import sys
from datetime import date
import uvicorn

from start_local_workflow import configure


def prepare(path, redis_url=""):
    configure(path, auth=True, redis_url=redis_url)
    from app.auth import provision
    from app.database import init_db, SessionLocal
    from app.models import Store
    from app.seed import seed_database

    init_db()
    with SessionLocal() as db:
        seed_database(db, num_stores=240, days=84)
        shop = db.get(Store, "S0001")
        accounts = {}
        for name, scope in (("admin", ""), ("ops", shop.region), ("manager", shop.id)):
            password = secrets.token_urlsafe(16)
            provision(db, name, password, name, scope, replace=True)
            accounts[name] = password
    return accounts


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.exit("请在交互终端启动，避免将演示密码写入日志")
    path = Path(__file__).resolve().parents[1] / "data" / f"phase5_{date.today()}.db"
    users = prepare(path, os.getenv("PHASE5_REDIS_URL", ""))
    print("本机演示 http://127.0.0.1:8015/?mode=local#overview  本次密码（重启更换）")
    for name, password in users.items():
        print(name, password)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8015, access_log=False)
