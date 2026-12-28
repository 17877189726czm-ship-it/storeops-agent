"""可在无本机数据库、凭据及历史归档的检出目录运行。"""
import ast
from collections import Counter
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_static_assets():
    page = (ROOT/"static/index.html").read_text(encoding="utf-8-sig")
    paths = re.findall(r'(?:src|href)="(/static/[^"?]+)', page)
    assert paths and len(paths) == len(set(paths))
    for path in paths:
        assert (ROOT/path.lstrip("/")).is_file(), path


def test_local_demo_ports():
    services = yaml.safe_load((ROOT/"docker-compose.yml").read_text(encoding="utf8"))["services"]
    for key, port in (("app",8000), ("mysql",3306), ("redis",6379)):
        assert services[key]["ports"] == [f"127.0.0.1:{port}:{port}"]


def test_local_artifacts_excluded():
    for filename in (".gitignore", ".dockerignore"):
        rules = (ROOT/filename).read_text(encoding="utf-8-sig").splitlines()
        assert {".env", ".env.*", "data/", "backups/", "eval/reports/"} <= set(rules)
        assert rules.index("!.env.example") > rules.index(".env.*")


def test_python_entrypoints():
    """编译检查，不导入或执行任何 Dify 节点和启动脚本。"""
    files = [ROOT/"main.py"]
    for folder in ("app", "scripts", "dify", "mock_services", "tests"):
        files.extend((ROOT/folder).rglob("*.py"))
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        compile(tree, str(path), "exec")
        names = Counter(n.name for n in tree.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
        assert not [k for k, count in names.items() if count > 1], path
