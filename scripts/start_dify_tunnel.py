"""先验证本地演示网关，再申请一次 Cloudflare 临时隧道。"""
import re
import subprocess

from check_dify_metrics import ROOT, main as check_gateway


def main():
    if not __debug__:
        raise RuntimeError("请不要用 -O 跳过网关检查")
    check_gateway()
    exe = ROOT / "data/cloudflared.exe"
    cmd = [str(exe), "tunnel", "--url", "http://127.0.0.1:8013"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as proc:
        try:
            for line in proc.stdout:
                match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
                if match:
                    url = match.group()
                    print("API_BASE_URL =", url, flush=True)
                    print("13A GET =", url + "/api/tools/health", flush=True)
                elif "status 429" in line:
                    print("Cloudflare 限制了本次申请。未获得公网地址，请稍后再试，勿连续重启。", flush=True)
                elif "Registered tunnel connection" in line:
                    print("隧道已连接。请保持终端运行，按 Ctrl+C 关闭。", flush=True)
                elif " ERR " in line or "failed" in line:
                    print(line.rstrip(), flush=True)
            return proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
