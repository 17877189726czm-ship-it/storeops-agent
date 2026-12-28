"""Send one normal Windows Ctrl+C to the dedicated 17C console, never force-kill."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

PORTS = (8017, 8018, 13317, 16380)


def owners():
    rows = subprocess.check_output(["netstat.exe", "-ano", "-p", "tcp"]).decode(errors="ignore")
    return {int(f[1].split(":")[-1]): int(f[4]) for line in rows.splitlines()
            if len(f := line.split()) == 5 and f[3] == "LISTENING"
            and f[1] in {f"127.0.0.1:{p}" for p in PORTS}}


def validate(pid, gateway):
    cmd = r"""
    $ErrorActionPreference='Stop'
    $main=Get-CimInstance Win32_Process -Filter 'ProcessId=MAINPID'
    if ($main.Name -ne 'python.exe' -or $main.CommandLine -notmatch '(?i)[\\/]start_phase17c\.py("?)(\s|$)') {exit 2}
    $kids=Get-CimInstance Win32_Process -Filter 'ParentProcessId=MAINPID'
    if (-not ($kids | Where-Object {$_.ProcessId -eq GATEPID -and $_.CommandLine -match 'app\.dify_strict_gateway:app'})) {exit 3}
    $allowed=@($main.ProcessId,$main.ParentProcessId,GATEPID)
    foreach ($worker in $kids) {
        if ($worker.Name -in 'wsl.exe','mysqld.exe') {
            $allowed+=$worker.ProcessId
            $nested=Get-CimInstance Win32_Process -Filter "ParentProcessId=$($worker.ProcessId)"
            $allowed+=@($nested | Where-Object {$_.Name -eq $worker.Name} | Select-Object -ExpandProperty ProcessId)
        }
    }
    $allowed | ConvertTo-Json -Compress
    """
    out = subprocess.check_output(["powershell.exe","-NoProfile","-Command",
        cmd.replace("MAINPID",str(pid)).replace("GATEPID",str(gateway))])
    return set(json.loads(out))


def notify(pid, allowed, send):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel.AttachConsole(pid):
        return 2
    try:
        processes = (ctypes.c_ulong * 128)()
        n = kernel.GetConsoleProcessList(processes, len(processes))
        attached = set(processes[:n])
        for other in attached - allowed - {os.getpid()}:
            handle = kernel.OpenProcess(0x1000, False, other)
            if handle:
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_ulong(len(buf))
                    if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                        name = Path(buf.value).name.lower()
                        if name in ("conhost.exe", "openconsole.exe"):
                            allowed.add(other)
                        elif not send:
                            print("Additional process:", name, other, flush=True)
                finally:
                    kernel.CloseHandle(handle)
        if not 0 < n <= len(processes) or pid not in attached or attached - allowed - {os.getpid()}:
            return 3
        if send:
            if not kernel.SetConsoleCtrlHandler(None, True) or not kernel.GenerateConsoleCtrlEvent(0, 0):
                return 4
            time.sleep(.4)
        return 0
    finally:
        kernel.FreeConsole()


def main():
    current = owners()
    print("Local ports:", current, flush=True)
    if not current:
        return 0
    if not {8017,8018} <= current.keys():
        sys.exit("Incomplete 17C stack. No signal sent.")
    pid = current[8017]
    allowed = validate(pid,current[8018])
    send = sys.argv[1:] == ["--stop"]
    child = "import sys;sys.path.insert(0,sys.argv[1]);from stop_phase17c import notify;sys.exit(notify(int(sys.argv[2]),set(map(int,sys.argv[4:])),sys.argv[3]=='stop'))"
    if owners() != current:
        sys.exit("Ports changed. No signal sent.")
    result = subprocess.run([sys.executable,"-c",child,str(Path(__file__).resolve().parent),
                            str(pid),"stop" if send else "check",*map(str,allowed)],
                           creationflags=subprocess.DETACHED_PROCESS,
                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    code = result.returncode
    if result.stdout:
        print(result.stdout.decode(errors="replace"))
    if code:
        sys.exit(f"Console check or Ctrl+C failed ({code}). No forced termination.")
    if not send:
        print("Console verified. Check only.")
        return 0
    print("Ctrl+C sent. Waiting for cleanup...")
    for _ in range(45):
        time.sleep(1)
        if not owners():
            print("17C stopped. All four ports released.")
            return 0
    sys.exit(f"Still listening: {owners()}. Do not restart yet.")


if __name__ == "__main__":
    sys.exit(main())
