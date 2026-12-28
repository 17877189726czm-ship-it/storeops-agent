"""17C 本机独立数据服务。只处理 data/phase17c，退出时保留 MySQL 数据。"""
import json
import os
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from pathlib import Path
from time import sleep

import pymysql
import redis

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "data/phase17c"
HOST = "127.0.0.1"
DB = "storeops17c"


def check_ports(*ports, retries=30):
    # 退出后 WSL 回环转发可能需要片刻才释放。每次重新核对全部端口。
    for attempt in range(retries + 1):
        for port in ports:
            with socket.socket() as probe:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    probe.bind((HOST, port))
                except OSError as exc:
                    if attempt == retries:
                        raise RuntimeError(
                            f"端口 {port} 仍不可用（{exc}），请检查是否另有 17C 实例或端口被占用"
                        ) from None
                    if attempt == 0:
                        print(f"端口 {port} 暂不可用，等待释放，最多 {retries * .5:g} 秒…", flush=True)
                    break
        else:
            return
        sleep(.5)


def wait_ready(proc, connect):
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("独立服务意外退出，请检查启动日志")
        try:
            return connect()
        except (pymysql.OperationalError, redis.ConnectionError, redis.TimeoutError, OSError):
            sleep(.25)
    raise RuntimeError("独立服务启动超时")


def finish(proc):
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=10)


@contextmanager
def mysql(binary):
    import _winapi
    HOME.mkdir(exist_ok=True)
    # Windows mysqld 处理中文绝对路径可能截断到盘符，临时目录联接只用于路径兼容。
    with TemporaryDirectory(prefix="storeops17c_") as tmp:
        alias = Path(tmp) / "instance"
        if not str(alias).isascii():
            raise RuntimeError("请指定纯英文 TEMP 路径")
        _winapi.CreateJunction(str(HOME), str(alias))
        try:
            if not alias.samefile(HOME):
                raise RuntimeError("数据路径不匹配")
            with _mysql(binary, alias) as instance:
                yield instance
        finally:
            os.rmdir(alias)


@contextmanager
def _mysql(binary, alias):
    conf = HOME / "credentials.json"
    data = HOME / "db"
    init = HOME / "bootstrap.sql"
    if not conf.exists():
        if data.exists():
            raise RuntimeError("现有 17C 库缺少凭据，拒绝重新初始化")
        with conf.open("x", encoding="ascii") as out:
            json.dump({k: secrets.token_hex(32) for k in ("root","web17c","read17c")}, out)
    keys = json.loads(conf.read_text(encoding="ascii"))
    args = [str(binary.resolve()), "--no-defaults", "--console", "--mysqlx=0", "--port=13317",
            "--bind-address=127.0.0.1", "--secure-file-priv=NULL",
            "--innodb-buffer-pool-size=64M", "--datadir=" + str(alias / "db")]
    if not data.exists():
        init.write_text(
            f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{keys['root']}';\n"
            f"CREATE DATABASE {DB} CHARACTER SET utf8mb4;\n"
            f"CREATE USER 'web17c'@'127.0.0.1' IDENTIFIED BY '{keys['web17c']}';\n"
            f"CREATE USER 'read17c'@'127.0.0.1' IDENTIFIED BY '{keys['read17c']}';\n"
            f"GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, INDEX, REFERENCES ON {DB}.* TO 'web17c'@'127.0.0.1';\n",
            encoding="ascii")
        subprocess.run(args + ["--initialize-insecure"], cwd=HOME, check=True, timeout=100)
    if init.exists():
        args.append("--init-file=" + str(alias / init.name))
    proc = subprocess.Popen(args, cwd=HOME, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    admin = None
    try:
        admin = wait_ready(proc, lambda: pymysql.connect(host=HOST, port=13317, user="root",
                           password=keys["root"], database=DB, connect_timeout=1, read_timeout=3, autocommit=True))
        init.unlink(missing_ok=True)
        os.environ.update(DATABASE_URL="", DB_BACKEND="mysql", MYSQL_HOST=HOST, MYSQL_PORT="13317",
                          MYSQL_USER="web17c", MYSQL_PASSWORD=keys["web17c"], MYSQL_DB=DB)
        yield admin, keys["read17c"]
    finally:
        try:
            if admin:
                with admin.cursor() as cur:
                    cur.execute("SHUTDOWN")
                admin.close()
        finally:
            finish(proc)


@contextmanager
def redis_server():
    password = secrets.token_hex(32)
    # 配置走标准输入，密码不出现在进程参数里。
    proc = subprocess.Popen(["wsl.exe", "-d", "Ubuntu", "--", "sh", "-c",
        "cd data/redis17b && export LD_LIBRARY_PATH=./usr/lib/x86_64-linux-gnu && exec ./usr/bin/redis-server -"],
        cwd=ROOT, stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    client = redis.Redis(host=HOST, port=16380, password=password, socket_connect_timeout=1,
                         retry=redis.retry.Retry(redis.backoff.NoBackoff(), 0),
                         socket_timeout=2)
    ready = False
    try:
        proc.stdin.write(('bind 127.0.0.1\nport 16380\nsave ""\nappendonly no\n'
                          f'requirepass {password}\nloglevel warning\n').encode())
        proc.stdin.close()
        ready = wait_ready(proc, client.ping)
        os.environ.update(REDIS_URL=f"redis://:{password}@{HOST}:16380/0", CACHE_NAMESPACE="phase17c")
        yield client
    finally:
        try:
            if ready and proc.poll() is None:
                try:
                    client.execute_command("SHUTDOWN", "NOSAVE")
                except (redis.ConnectionError, redis.TimeoutError):
                    pass
        finally:
            client.close()
            finish(proc)
