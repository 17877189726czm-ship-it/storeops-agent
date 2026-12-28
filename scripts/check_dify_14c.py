"""检查本项目 Dify 导出包的网关配置，不输出变量值或执行节点代码。"""
from pathlib import Path
import re
import sys
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]


class AuditError(Exception):
    pass


def check(path):
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != ["app.yaml", "manifest.yaml"]:
            raise AuditError("需单独审核附加文件")
        if any(item.file_size > 4_000_000 for item in archive.infolist()):
            raise AuditError("导出文件超出预期大小")
        workflow = yaml.safe_load(archive.read("app.yaml"))["workflow"]
    env = workflow["environment_variables"]
    names = {v["name"]: v["value_type"] for v in env}
    if len(env) != 2 or names != {"API_BASE_URL": "string", "API_TOKEN": "secret"}:
        raise AuditError("请核查环境变量名称和类型")
    if any(v.get("value") for v in env):
        raise AuditError("备份前需清空地址并移除密钥值")
    nodes = [n["data"] for n in workflow["graph"]["nodes"]
             if n["data"]["type"] == "http-request"]
    if sorted(n["title"][:3] for n in nodes) != ["13" + c for c in "BCDEFGH"]:
        raise AuditError("HTTP 节点清单已变化")
    for n in nodes:
        auth = n["authorization"]
        config = auth["config"]
        if not (n["url"].startswith("{{#env.API_BASE_URL#}}/api/tools/")
                and n["ssl_verify"] is True and auth["type"] == "api-key"
                and config["type"] == "bearer" and config["api_key"] == "{{#env.API_TOKEN#}}"
                and not re.search(r"(?im)^\s*authorization\s*:", n["headers"])):
            raise AuditError("HTTP 地址、TLS 或鉴权配置异常")
    print("通过：环境变量为空，13B 至 13H 均使用统一地址、Secret Bearer 和 TLS 校验")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]) if len(sys.argv) > 1 else
              next((ROOT / "backups/dify/14B").glob("*.ifpkg")))
    except AuditError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("无法读取预期的导出结构，请检查文件和节点配置") from None

