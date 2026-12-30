"""20B 单实例启动器。停止请求只发给本项目当前持锁的会话。"""
import argparse
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

if __package__:
    from . import monitor_phase19c as mon
    from . import store_backup
    from .phase17c_data import check_ports
else:
    import monitor_phase19c as mon
    import store_backup
    from phase17c_data import check_ports

ROOT = mon.ROOT
HOME = ROOT / "data/phase20b"
PORTS = {"local": (8020,), "cloud": (8017, 8018, 13317, 16380, 4040)}


class LaunchError(Exception):
    """只包含可安全显示的诊断。"""


@contextmanager
def lease(folder, message):
    with ExitStack() as stack:
        try:
            stack.enter_context(mon.exclusive(folder))
        except (PermissionError, BlockingIOError):
            raise LaunchError(message) from None
        yield


def active(folder):
    if not (folder / "monitor.lock").exists():
        return None
    try:
        with mon.exclusive(folder):
            return None
    except (PermissionError, BlockingIOError):
        pass
    path = folder / "session"
    if not path.exists():
        raise LaunchError("启动器正在切换状态，请稍后重试。")
    tag = path.read_text(encoding="ascii")
    if not re.fullmatch(r"(local|cloud)-[0-9a-f]{32}", tag):
        raise LaunchError("会话记录异常，请检查启动终端。")
    return tag


@contextmanager
def session(folder, mode):
    with lease(folder, "已有 20B 实例，请先查看状态。"):
        tag = mode + "-" + secrets.token_hex(16)
        stop = folder / (tag + ".stop")
        path = folder / "session"
        mon.save(path, tag)
        try:
            yield stop
        finally:
            path.unlink(missing_ok=True)
            stop.unlink(missing_ok=True)


def free(ports, retries=0):
    try:
        check_ports(*ports, retries=retries)
    except RuntimeError as exc:
        raise LaunchError(str(exc)) from None


def stop_current(folder, timeout=120, *, expected=None):
    tag = active(folder)
    if expected is not None and tag != expected:
        raise LaunchError("实例已变化，取消重启。")
    if tag is None:
        print("没有受 20B 管理的实例。其他服务保持原状。")
        return
    signal = folder / (tag + ".stop")
    signal.touch()
    print("已发送停止请求，等待当前任务结束和服务释放。", flush=True)
    deadline = time.monotonic() + timeout
    while True:
        try:
            current = active(folder)
        except LaunchError:
            current = tag
        if current != tag:
            break
        if time.monotonic() >= deadline:
            raise LaunchError("等待超时，停止请求仍有效。请检查启动窗口，未强杀进程。")
        time.sleep(.25)
    signal.unlink(missing_ok=True)
    if current is None:
        free(PORTS[tag.split("-")[0]], retries=30)
        print("原会话已结束，端口已释放。")
    else:
        print("原会话已结束，后续实例保持运行。")


def preflight(mode, mysqld):
    if sys.version_info < (3, 11) or not __debug__:
        raise LaunchError("请使用 Python 3.11+，不要加 -O。")
    free(PORTS[mode])
    from importlib.util import find_spec
    required = ("uvicorn", "fastapi", "sqlalchemy", "dotenv", "apscheduler", "pydantic_settings",
                "numpy", "openai", "cryptography")
    absent = [name for name in required if find_spec(name) is None]
    if absent:
        raise LaunchError("缺少依赖 " + ", ".join(absent) + "，请安装 requirements.txt。")
    if mode == "local":
        return
    return cloud_config(mysqld)


def cloud_config(mysqld):
    """仅核对本机部署文件，可以在旧版服务运行期间单独验证。"""
    if os.name != "nt" or not shutil.which("wsl.exe"):
        raise LaunchError("云端模式需要 Windows 和 WSL Ubuntu。")
    # Redis 可执行文件是 Linux 符号链接，Windows stat 会返回 WinError 1920。
    redis = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "test", "-x",
                            "data/redis17b/usr/bin/redis-server"], cwd=ROOT,
                           capture_output=True, timeout=25)
    if redis.returncode:
        raise LaunchError("请在 WSL Ubuntu 中核对 data/redis17b/usr/bin/redis-server 可执行权限。")
    files = [mysqld, ROOT/"data/ngrok/ngrok.exe",
             ROOT/"data/local_workflow.db", ROOT/"data/phase15a.db", ROOT/".env", ROOT/".env.dify-strict"]
    missing = [p.name for p in files if not p.is_file()]
    if missing:
        raise LaunchError("缺少部署文件 " + ", ".join(missing) + "。新环境可先用 Local。")
    if (ROOT/"data/phase17c/db").exists() and not (ROOT/"data/phase17c/credentials.json").is_file():
        raise LaunchError("已有 MySQL 数据目录但缺少配套凭据，拒绝初始化。")
    from dotenv import dotenv_values
    from start_dify_ngrok import agent_config
    from start_phase17c import identity, gateway_config
    if not (dotenv_values(ROOT/".env", interpolate=False).get("DIFY_CHATFLOW_KEY") or "").startswith("app-"):
        raise LaunchError("请核对 .env 的 DIFY_CHATFLOW_KEY。")
    try:
        identity()
        gateway_config(True)
    except Exception:
        raise LaunchError("请核对 15A 账号及 .env.dify-strict 独立令牌和 S0145 映射。") from None
    cmd, env = agent_config(True)
    for name in list(env):
        if name.upper().startswith(("MYSQL_", "REDIS_", "WORKFLOW_", "DIFY_", "WECOM_", "DASHSCOPE_",
                                    "DATABASE_URL", "OPENAI_")):
            del env[name]
    return cmd, env


def ready_url(proc, stop):
    import httpx
    from start_dify_ngrok import agent_url, verify_17c
    deadline = time.monotonic() + 45
    with httpx.Client(timeout=2, trust_env=False) as c:
        while time.monotonic() < deadline and not stop.exists():
            if proc.poll() is not None:
                raise LaunchError("ngrok 提前退出，请检查本机授权和隧道配额。")
            try:
                rows = c.get("http://127.0.0.1:4040/api/tunnels").raise_for_status().json()["tunnels"]
            except (httpx.HTTPError, KeyError, ValueError):
                rows = []
            if rows:
                if len(rows) != 1 or rows[0]["config"]["addr"] != "http://127.0.0.1:8018":
                    raise LaunchError("隧道映射异常，要求仅转发 8018。")
                url = agent_url({"url":rows[0]["public_url"], "msg":"started tunnel"})
                if not url:
                    raise LaunchError("未识别的隧道地址。")
                verify_17c(url)
                print("已验证匿名访问被拒绝。请核对 Dify API_BASE_URL =", url, flush=True)
                return
            time.sleep(.4)
    if not stop.exists():
        raise LaunchError("ngrok 就绪超时，请检查网络和 4040 管理端口。")


@contextmanager
def tunnel(config, stop):
    cmd, env = config
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ready_url(proc, stop)
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def restart(mysqld):
    tag = active(HOME)
    if not tag:
        raise LaunchError("没有运行中的受管实例，请使用原启动入口。")
    mode = tag.split("-")[0]
    if mode == "cloud":
        cloud_config(mysqld)
    else:
        # Failure here must leave the currently running instance alone.
        store_backup.create("local", source=HOME/"local.db")
    stop_current(HOME, expected=tag)
    launch(mode, mysqld)


def scheduled_backup(server, done, db):
    while not done.is_set():
        if not server.started:
            done.wait(1)
            continue
        try:
            saved = store_backup.daily("local", source=db)
            if saved:
                print("本地备份及恢复校验通过", saved, flush=True)
        except Exception as exc:
            print("自动备份失败", type(exc).__name__, "一小时后重试", flush=True)
        done.wait(3600)


def serve(server, stop, agent=None, *, backup_db=None):
    if stop.exists():
        return
    done = threading.Event()
    errors = []

    def monitor():
        try:
            mon.watch_locked(mon.OUT, "watch", done)
        except Exception:
            errors.append("监控写入失败，请核对 data/phase19c。")

    def control():
        watcher = None
        try:
            while not done.wait(.2):
                if stop.exists() or errors:
                    break
                if agent is not None and agent.poll() is not None:
                    errors.append("隧道已退出，正在关闭本次服务。")
                    break
                if server.started and agent is not None and watcher is None:
                    watcher = threading.Thread(target=monitor)
                    watcher.start()
        except Exception:
            errors.append("停止信号检查失败。")
        finally:
            server.should_exit = True
            done.set()
            if watcher is not None:
                watcher.join()

    backup = None
    if backup_db is not None:
        backup = threading.Thread(target=scheduled_backup, args=(server, done, backup_db))
        backup.start()
    thread = threading.Thread(target=control)
    thread.start()
    try:
        server.run()
    finally:
        done.set()
        thread.join()
        if backup:
            backup.join()
    if errors:
        raise LaunchError(errors[0])
    if not server.started and not stop.exists():
        raise LaunchError("Web 启动未完成，请检查上方日志。")


def cloud(server, stop, config):
    if stop.exists():
        return
    import check_strict_live
    print("正在核对 S0145 权限及网关，再开启隧道。", flush=True)
    check_strict_live.run(phase17c=True)
    if not stop.exists():
        with tunnel(config, stop) as agent:
            serve(server, stop, agent)


def launch(mode, mysqld, check=False):
    if not check:
        current = active(HOME)
        if current:
            running = current.split("-")[0]
            url = ("http://127.0.0.1:8017/?mode=chatflow#qa" if running == "cloud"
                   else "http://127.0.0.1:8020/?mode=local#qa")
            print("已有实例正在运行或启动中，本次未重复启动。模式", running, flush=True)
            print("请在浏览器中打开", url, flush=True)
            if running == "cloud":
                print("账号 demo15a，临时密码在首次启动窗口。", flush=True)
            raise LaunchError("需要重新启动时，请先运行 StoreOps-Stop.cmd，等待端口释放。")
        print("正在检查启动条件，请保持此窗口打开。", flush=True)
    with session(HOME, mode) as stop:
        config = preflight(mode, mysqld)
        if mode == "cloud":
            with lease(mon.OUT, "19C 监控已运行，请先在原窗口结束监控。"):
                if not check and not stop.exists():
                    import start_phase17c
                    start_phase17c.main(["--cloud", "--mysqld", str(mysqld)],
                                        serve=lambda server: cloud(server, stop, config))
        elif not check:
            import uvicorn
            from start_local_workflow import configure
            configure(HOME/"local.db")
            os.environ.update(STOREOPS_SKIP_DOTENV="1", DIFY_CHATFLOW_KEY="", DIFY_CHATFLOW_GRANTS="{}")
            print("独立本地演示 http://127.0.0.1:8020/?mode=local#qa", flush=True)
            serve(uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=8020,
                                                access_log=False)), stop, backup_db=HOME/"local.db")
        if check:
            print("静态预检通过，未启动业务服务。")


def status():
    tag = active(HOME)
    mode = tag.split("-")[0] if tag else None
    print("20B 管理模式", mode or "无。已有服务不受停止按钮影响。以下检查原有云端服务。")
    if mode == "local":
        import httpx
        with httpx.Client(timeout=3, trust_env=False) as c:
            ready = c.get("http://127.0.0.1:8020/readyz")
            if ready.status_code != 204:
                raise LaunchError(f"本地 8020 未就绪，HTTP {ready.status_code}")
            c.get("http://127.0.0.1:8020/api/meta").raise_for_status()
        print("本地 8020 正常")
        return 0
    checks = mon.probe()
    for name, row in checks.items():
        print(name, "正常" if row["ok"] else "未就绪")
    return int(not all(row["ok"] for row in checks.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "check", "stop", "status", "restart", "check-config"])
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--mysqld", type=Path, default=os.getenv("STOREOPS_MYSQLD", "D:/musql/bin/mysqld.exe"))
    args = parser.parse_args()
    try:
        if args.action == "check-config":
            cloud_config(args.mysqld.resolve())
            print("云端本机文件与账号配置检查通过。未启动服务或连接云端。")
        elif args.action == "restart":
            restart(args.mysqld.resolve())
        elif args.action == "stop":
            stop_current(HOME)
        elif args.action == "status":
            return status()
        else:
            launch("cloud" if args.cloud else "local", args.mysqld.resolve(), args.action == "check")
        return 0
    except KeyboardInterrupt:
        print("已中断，请通过 Status 确认服务状态。")
        return 130
    except LaunchError as exc:
        print(exc)
    except Exception as exc:
        print("操作未完成", type(exc).__name__, "请检查 docs/development/PHASE20B.md 及启动窗口。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
