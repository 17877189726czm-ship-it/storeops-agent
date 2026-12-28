"""打包当前 Git 提交，解压后运行离线验收。"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def build():
    git = ["git", "-c", "safe.directory=" + ROOT.as_posix()]
    if subprocess.check_output(git + ["status", "--porcelain"], cwd=ROOT):
        sys.exit("工作区有未提交文件，请核对后再打包。")
    commit = subprocess.check_output(git + ["rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    name = "StoreOps-" + commit[:10]
    out = ROOT / "data/releases"
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temp:
        archive = Path(temp) / (name + ".zip")
        subprocess.run(git + ["archive", "--format=zip", "--prefix="+name+"/",
                              "-o", str(archive), commit], cwd=ROOT, check=True)
        with ZipFile(archive) as z:
            for entry in z.infolist():
                p = Path(entry.filename)
                if (p.parts[0] != name or set(p.parts) & {"..", "data", "backups", ".git", ".venv",
                        "__pycache__", "reports"} or (p.name.startswith(".env") and p.name != ".env.example")
                        or p.suffix.lower() in {".db",".sqlite",".sqlite3",".pem",".key",".log",".ifpkg",".pfx"}
                        or entry.external_attr >> 28 == 10):
                    sys.exit("拒绝打包 " + entry.filename)
            z.extractall(temp)
        work = Path(temp) / name
        env = dict(os.environ, STOREOPS_SKIP_DOTENV="1", PYTHONUTF8="1")
        def run(*cmd):
            subprocess.run(cmd, cwd=work, env=env, check=True)
        run(sys.executable,"scripts/check_distribution.py")
        run(sys.executable,"scripts/storeops.py","check")
        run(sys.executable,"-m","pytest","-p","no:cacheprovider")
        run("node","--test",*map(str,sorted((work/"tests").glob("qa_*.test.cjs"))))
        run(sys.executable,"scripts/eval_phase18.py")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        target = out / archive.name
        if target.exists() and target.read_bytes() != archive.read_bytes():
            sys.exit("同名包内容不同，保留原文件。")
        shutil.copyfile(archive,target)
        target.with_suffix(".zip.sha256").write_text(digest+"  "+archive.name+"\n", encoding="ascii")
        print(target, digest)


if __name__ == "__main__":
    build()
