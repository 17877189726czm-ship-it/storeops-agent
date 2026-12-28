"""17D 在线服务只读巡检，可选核对指定的 15A 导出包。不启动服务，不访问公网。"""
import argparse
import json
import socket
import re
import ast
from collections import Counter
from graphlib import TopologicalSorter, CycleError
from pathlib import Path

import httpx


class Problem(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Problem(message)


def graph_check(graph):
    nodes = {item["id"]: item["data"] for item in graph["nodes"]}
    require(len(nodes) == len(graph["nodes"]), "节点 ID 重复")
    outgoing = {k: {} for k in nodes}
    parents = {k: set() for k in nodes}
    for edge in graph["edges"]:
        a, b, port = edge["source"], edge["target"], edge["sourceHandle"]
        require(a in nodes and b in nodes and port not in outgoing[a], "存在错误连线或重复出口")
        outgoing[a][port] = b
        parents[b].add(a)
    try:
        tuple(TopologicalSorter(parents).static_order())
    except CycleError:
        raise Problem("存在环路") from None
    starts = [k for k, v in nodes.items() if v["type"] == "start"]
    require(len(starts) == 1 and not parents[starts[0]], "起点异常")
    for k, data in nodes.items():
        kind = data["type"]
        if kind == "answer":
            expected = set()
            require(data.get("answer", "").strip(), "存在空回复模板")
        elif kind == "if-else":
            expected = {c["case_id"] for c in data["cases"]} | {"false"}
        elif kind in ("llm", "http-request"):
            expected = {"success-branch", "fail-branch"}
            require(data.get("error_strategy") == "fail-branch", "未配置异常分支")
            # 云端导出可能同时保留普通出口和成功出口。
            if "source" in outgoing[k]:
                require(outgoing[k]["source"] == outgoing[k].get("success-branch"),
                        "普通出口与成功出口目标不一致")
                expected.add("source")
            require(outgoing[k].get("fail-branch") != outgoing[k].get("success-branch"),
                    "成功和失败出口混接")
        else:
            expected = {"source"}
        require(set(outgoing[k]) == expected, "节点出口缺失或多余，请检查回复连线和异常分支")
        require(k in starts or len(parents[k]) == 1, "存在孤立或多入口节点")

    def find(prefix):
        ids = [k for k,v in nodes.items() if v["title"].startswith(prefix)]
        require(len(ids) == 1, prefix + " 节点缺失或重复")
        return ids[0]

    for letter in "BCDEFGH":
        name = "13" + letter
        parse, reply = find(name+"3-"), find(name+"4-")
        require(nodes[reply]["type"] == "answer" and
                "{{#" + parse + ".answer#}}" in nodes[reply]["answer"], name+" 回复变量绑定错误")
        if letter == "H":
            writer = find("12D-13H")
            require(outgoing[parse].get("source") == writer and outgoing[writer].get("source") == reply,
                    "请核对 13H3 → 12D-13H → 13H4")
    return f"{len(nodes)} 个节点，{len(graph['edges'])} 条连线，13B 至 13H 回复绑定通过"


def binding_check(workflow):
    graph = workflow["graph"]
    graph_check(graph)
    nodes = {n["id"]: n["data"] for n in graph["nodes"]}
    parents = {e["target"]: e["source"] for e in graph["edges"]}
    fields = {"sys": {"query": "string", "user_id": "string"}}
    for key, group in (("env", "environment_variables"), ("conversation", "conversation_variables")):
        fields[key] = {v["name"]: v["value_type"] for v in workflow[group]}
    for key, node in nodes.items():
        kind = node["type"]
        if kind == "start":
            fields[key] = {v["variable"]: "string" for v in node["variables"]}
        elif kind == "code":
            fields[key] = {k:v["type"] for k,v in node["outputs"].items()}
            # 仅解析签名，绝不执行导出代码。
            funcs = [f for f in ast.parse(node["code"]).body if isinstance(f, ast.FunctionDef)
                     and f.name == "main"]
            names = [v["variable"] for v in node["variables"]]
            require(len(funcs) == 1 and sorted(names) == sorted(arg.arg for arg in funcs[0].args.args),
                    node["title"][:4] + " 代码参数不匹配")
        elif kind == "llm":
            fields[key] = {"text": "string"}
        elif kind == "http-request":
            fields[key] = {"body": "string", "status_code": "number"}
            require(node["ssl_verify"] and node["method"] == "post" and
                    node["url"].startswith("{{#env.API_BASE_URL#}}/api/tools/") and
                    "{{#env.API_TOKEN#}}" in str(node["authorization"]) and
                    "{{#sys.user_id#}}" in node["headers"] and
                    ".request_body#}}" in str(node["body"]), "接口配置缺失")

    counts = Counter()
    for key, node in nodes.items():
        allowed = {"sys", "env", "conversation"}
        cursor = key
        while cursor in parents:
            cursor = parents[cursor]
            allowed.add(cursor)

        def verify(selector, category, expected=None):
            source, name = selector
            actual = fields.get(source, {}).get(name)
            require(source in allowed and actual and (not expected or expected == actual),
                    node["title"][:4] + " 引用不存在、非上游或类型不符")
            counts[category] += 1

        if node["type"] == "code":
            for var in node["variables"]:
                verify(var["value_selector"], "code_inputs", var["value_type"])
        for case in node.get("cases", []):
            for cond in case["conditions"]:
                verify(cond["variable_selector"], "conditions", cond["varType"])
        for item in node.get("items", []):
            require(item["variable_selector"] == ["conversation", "biz_memory"] and
                    item["input_type"] == "variable" and item["operation"] == "over-write",
                    "记忆赋值配置异常")
            verify(item["variable_selector"], "memory_targets", "string")
            verify(item["value"], "memory_sources", "string")
        raw = json.dumps(node, ensure_ascii=False)
        refs = re.findall(r"\{\{#([\w-]+)\.([\w-]+)#\}\}", raw)
        require(len(refs) == raw.count("{{#"), "模板引用格式异常")
        for ref in refs:
            verify(ref, "templates")
    return dict(counts)


def package_check(path):
    from backup_dify_14c import read
    require(path.stat().st_size <= 8000000, "导出包过大")
    workflow = read(path.read_bytes())["workflow"]
    counts = binding_check(workflow)
    return graph_check(workflow["graph"]) + f"，共核对 {sum(counts.values())} 处变量引用"


def tunnel_check(client):
    tunnels = client.get("http://127.0.0.1:4040/api/tunnels").raise_for_status().json()["tunnels"]
    targets = [t["config"]["addr"] for t in tunnels if t["public_url"].startswith("https://")]
    require("http://127.0.0.1:8014" not in targets, "检测到旧 8014 隧道，核对后改用 --phase17c")
    require(targets.count("http://127.0.0.1:8018") == 1, "请确认只有一条 HTTPS 隧道转到 8018")
    return "本机 ngrok 映射到 8018"


def web_check(client):
    url = "http://127.0.0.1:8017/api/"
    require(client.get(url+"auth/status").raise_for_status().json().get("enabled") is True
            and client.get(url+"meta").status_code == 401, "请核对登录保护")
    return "已开启登录保护，匿名请求被拒绝"


def gateway_check(client):
    res = client.get("http://127.0.0.1:8018/api/tools/health")
    require(res.status_code == 401 and res.json().get("detail") == "无效工具凭据", "请检查 8018 鉴权")
    return "匿名请求返回 401"


def data_check(port):
    with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
        with s.makefile("rb") as stream:
            if port == 13317:
                packet = stream.read(8)
                require(packet[3:7] == bytes([0, 10, 56, 46]), "未识别 MySQL 8 握手")
                return "MySQL 8 握手正常"
            s.sendall(b"*1\r\n$4\r\nPING\r\n")
            require(stream.readline(128).startswith(b"-NOAUTH "), "Redis 未要求认证或响应异常")
            return "Redis 要求认证"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="可选的脱敏 .ifpkg 文件")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    results = []
    def check(name, fn, *params):
        try:
            detail = fn(*params)
        except Problem as exc:
            detail = str(exc)
        except Exception as exc:
            # 导出包及 HTTP 响应可能包含凭据，绝不输出原文。
            detail = type(exc).__name__ + "，请核对服务或文件格式"
        else:
            results.append(dict(name=name, ok=True, detail=detail))
            return
        results.append(dict(name=name, ok=False, detail=detail))

    with httpx.Client(trust_env=False, follow_redirects=False, timeout=3) as c:
        check("Web 8017", web_check, c)
        check("MySQL 13317", data_check, 13317)
        check("Redis 16380", data_check, 16380)
        check("网关 8018", gateway_check, c)
        check("ngrok 4040", tunnel_check, c)
    if args.package:
        check("本地导出包", package_check, args.package)
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
    else:
        for row in results:
            print("PASS" if row["ok"] else "FAIL", row["name"], row["detail"])
    return int(any(not row["ok"] for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
