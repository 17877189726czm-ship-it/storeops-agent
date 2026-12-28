"""Open only the local metrics demo and validate the HTTPS URL from this agent."""
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time

import httpx
from dotenv import dotenv_values

from check_dify_metrics import ROOT, main as check_local, verify


def agent_url(event):
    url = event.get("url", "")
    if (event.get("msg") == "started tunnel" and isinstance(url, str)
            and re.fullmatch(r"https://[a-z0-9-]+\.ngrok(?:-free)?\.(?:app|dev)", url)):
        return url
    return None


def check_public(url):
    for attempt in range(3):
        try:
            with httpx.Client(base_url=url + "/api/tools/", timeout=15, follow_redirects=False,
                              verify=ssl.create_default_context(), trust_env=False,
                              proxy=os.getenv("HTTPS_PROXY") or os.getenv("https_proxy"),
                              headers={"ngrok-skip-browser-warning": "1"}) as client:
                verify(client)
            return
        except (httpx.HTTPError, AssertionError, ValueError, KeyError) as exc:
            if attempt == 2:
                raise SystemExit("公网验收未通过，隧道已停止。错误类型 " + type(exc).__name__) from None
            time.sleep(2)


def verify_17c(url):
    # 不向公网检测地址发送令牌。实际认证由 Dify HTTP 节点完成。
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False,
                      headers={"ngrok-skip-browser-warning":"1"}) as c:
        res = c.get(url + "/api/tools/health")
        if res.status_code != 401 or res.json().get("detail") != "无效工具凭据":
            raise SystemExit("未收到预期的网关鉴权拒绝，停止隧道")


def main():
    phase17c = sys.argv[1:] == ["--phase17c"]
    if sys.argv[1:] and not phase17c:
        raise SystemExit("仅支持 --phase17c 或不传参数")
    if phase17c:
        import check_strict_live
        check_strict_live.run(phase17c=True)
    else:
        check_local()
    cmd, env = agent_config(phase17c)
    return run_agent(cmd, env, phase17c)


def agent_config(phase17c):
    env = os.environ.copy()
    # Use the agent's direct connection. Keep the parent shell and HTTP client unchanged.
    for name in list(env):
        if name.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
            del env[name]
    token = dotenv_values(ROOT / ".env.ngrok", encoding="utf-8-sig", interpolate=False).get("NGROK_AUTHTOKEN")
    if token:
        if any(ch.isspace() for ch in token.strip()):
            raise SystemExit(".env.ngrok 的值只填写令牌，请去掉 ngrok config add-authtoken 命令前缀。")
        env["NGROK_AUTHTOKEN"] = token.strip()
    config = Path(env["LOCALAPPDATA"]) / "ngrok/ngrok.yml"
    if not env.get("NGROK_AUTHTOKEN") and not config.is_file():
        raise SystemExit("请在项目 .env.ngrok 中保存 NGROK_AUTHTOKEN 或完成客户端授权。")
    exe = ROOT / "data/ngrok/ngrok.exe"
    cmd = [str(exe), "http", "http://127.0.0.1:8018" if phase17c else "http://127.0.0.1:8013", "--inspect=false",
           "--log=stdout", "--log-format=json"]
    return cmd, env


def run_agent(cmd, env, phase17c):
    with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as proc:
        try:
            for line in proc.stdout:
                # 认证错误可能包含密钥，不输出原始日志。
                code = re.search(r"ERR_NGROK_\d+", line)
                if code:
                    print("ngrok", code.group(), flush=True)
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                url = agent_url(event)
                if url:
                    print("已获得 HTTPS 地址，正在验证公网链路", flush=True)
                    if phase17c:
                        verify_17c(url)
                    else:
                        check_public(url)
                    print("API_BASE_URL =", url, flush=True)
                    print("13A GET =", url + "/api/tools/health", flush=True)
                    print("公网未授权请求被拒绝，请继续云端联调。" if phase17c else "公网验收通过。", flush=True)
                    print("请保持终端运行，按 Ctrl+C 关闭。", flush=True)
                elif event.get("msg") == "failed to reconnect session":
                    details = re.findall(r"(?i)timeout|refused|reset by peer|no such host|x509|EOF|tls handshake|unreachable", line)
                    print("ngrok 会话未连接", ", ".join(details), flush=True)
            return proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
