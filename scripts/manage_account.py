"""配置当前数据库的账号，密码从终端输入。"""
import argparse
from getpass import getpass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.auth import disable, provision
from app.config import settings
from app.database import SessionLocal, init_db
from app.models import Account
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["create", "reset", "disable"])
    parser.add_argument("username")
    parser.add_argument("--role", choices=["admin", "manager", "ops"])
    parser.add_argument("--value", default="")
    args = parser.parse_args()
    if not settings.auth_enabled:
        parser.error("请先设置 AUTH_ENABLED=true 并确认数据库")
    init_db()
    with SessionLocal() as db:
        user = db.scalar(select(Account).filter_by(username=args.username))
        if args.action != "create" and not user:
            parser.error("账号不存在")
        if args.action == "disable":
            disable(db, user)
        else:
            if not args.role:
                parser.error("请明确指定角色与范围")
            password = getpass("新密码（至少12个字符） ")
            if password != getpass("确认新密码 "):
                parser.error("两次输入不一致")
            provision(db, args.username, password, args.role, args.value, replace=args.action == "reset")
    print("账号设置已生效")


if __name__ == "__main__":
    main()
