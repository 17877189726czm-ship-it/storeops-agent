"""从 14C 快照构建独立验收应用，不执行包内代码。"""
import ast
from copy import deepcopy
from graphlib import TopologicalSorter
from hashlib import sha256
from io import BytesIO
from itertools import combinations
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import yaml

from build_dify_14b import ROOT, edge, move, encode
from backup_dify_14c import manifest, read


def code(filename):
    return (ROOT.parents[1] / "dify" / filename).read_text(encoding="utf-8-sig")


def build():
    raw = (ROOT / "14C/app.yaml").read_bytes()
    if sha256(raw).hexdigest() != "118b8cb62edc43aff471884dfefabd2e0fc3b6432bb0b0566346580f23102d9f":
        raise ValueError("输入快照变化，请重新审查")
    app = yaml.safe_load(raw)
    app["app"]["name"] = app["site"]["title"] = "门店经营智能体-V2-14E-隔离验收"
    g = app["workflow"]["graph"]
    nodes, edges = g["nodes"], g["edges"]
    def one(prefix):
        n, = [n for n in nodes if n["data"]["title"].startswith(prefix)]
        return n

    def clone(prefix, title, x, y):
        n = deepcopy(one(prefix))
        n["id"] = str(1810000000000 + len(nodes))
        n["data"]["title"] = title
        move(n, x, y)
        nodes.append(n)
        return n

    success = {(e["source"], e["target"]) for e in edges if e["sourceHandle"] == "success-branch"}
    edges[:] = [e for e in edges if not (e["sourceHandle"] == "source"
                and (e["source"], e["target"]) in success)]
    parsed, reply = one("13B3-"), one("13B4-")
    parsed["data"]["code"] = code("13B3_answer.py")
    parsed["data"]["outputs"]["store_id"] = {"children": None, "type": "string"}
    move(reply, 4160, -1200)
    save = clone("12C-13D", "12C-13B问数记忆构建", 3520, -1200)
    write = clone("12D-13D", "12D-13B问数记忆写入", 3840, -1200)
    for v in save["data"]["variables"]:
        if v["variable"] in ("status", "resolved_store"):
            v["value_selector"][0] = parsed["id"]
    write["data"]["items"][0]["value"][0] = save["id"]
    for letter in "BCDEFG":
        one("12C-13"+letter)["data"]["code"] = code("13D_memory.py")
    edges[:] = [e for e in edges if e["source"] != parsed["id"]]
    edges.extend([edge(parsed, save, "source"), edge(save, write, "source"), edge(write, reply, "source")])

    # HTTP 自带失败出口。空列表正常进入 10B，服务异常清理记忆后单独回复。
    ask = clone("13B1-", "10A0-检索请求构建", 2240, 2100)
    ask["data"].update(code=code("10A0_request.py"), variables=[
        dict(variable="query", value_type="string", value_selector=["sys", "query"])],
        outputs={"request_body": dict(children=None, type="string")})
    search = one("10A-")
    search["data"] = deepcopy(one("13B-")["data"])
    search["height"] = 176
    move(search, 2560, 2100)
    search["data"].update(title="10A-经营知识检索接口", url="{{#env.API_BASE_URL#}}/api/tools/knowledge")
    search["data"]["body"]["data"][0]["value"] = "{{#" + ask["id"] + ".request_body#}}"
    for n in nodes:
        d = n["data"]
        if d["type"] == "http-request":
            d["headers"] += "\nX-Dify-User:{{#sys.user_id#}}"
        if d["title"].startswith(("10B-", "10C-", "10D-", "10E-", "10F-", "14B-10D")):
            move(n, n["position"]["x"]+320, n["position"]["y"])
    parser = one("10B-")
    parser["data"]["code"] = code("10B_parse_knowledge.py")
    parser["data"]["variables"][0].update(value_type="string", value_selector=[search["id"], "body"])
    clear = clone("14B-10D失败", "14E-10A失败清理记忆", 2880, 2340)
    fallback = clone("14B-10D服务", "14E-10A知识检索异常回复", 3200, 2340)
    fallback["data"]["answer"] = "知识检索服务暂不可用，请稍后重试。涉及审批时请核对制度原文。"
    prev, = [e for e in edges if e["target"] == search["id"]]
    edges[:] = [e for e in edges if search["id"] not in (e["source"], e["target"])]
    edges.extend([edge(one("04-"), ask, prev["sourceHandle"]), edge(ask, search, "source"),
                  edge(search, parser, "success-branch"), edge(search, clear, "fail-branch"),
                  edge(clear, fallback, "source")])
    g["viewport"] = dict(x=40, y=30, zoom=0.28)
    return app


def verify(app):
    w = app["workflow"]
    assert all(not v["value"] for v in w["environment_variables"])
    nodes = {n["id"]: n for n in w["graph"]["nodes"]}
    edges = w["graph"]["edges"]
    assert len(nodes) == 96 and len(edges) == len(set(e["id"] for e in edges)) == 95
    parents, outputs = {k: set() for k in nodes}, {k: set() for k in nodes}
    for e in edges:
        s, t, port = e["source"], e["target"], e["sourceHandle"]
        assert port not in outputs[s]
        outputs[s].add(port)
        parents[t].add(s)
    ancestors = {}
    for i in TopologicalSorter(parents).static_order():
        d = nodes[i]["data"]
        assert len(parents[i]) == int(d["type"] != "start")
        ancestors[i] = parents[i].union(*(ancestors[p] for p in parents[i]))
        if d["type"] in ("http-request", "llm"):
            assert outputs[i] == {"fail-branch", "success-branch"}
        if d["type"] == "http-request":
            assert d["ssl_verify"] and "X-Dify-User:{{#sys.user_id#}}" in d["headers"]
            assert d["authorization"]["config"]["api_key"] == "{{#env.API_TOKEN#}}"
        if d["type"] == "code":
            fn, = [f for f in ast.parse(d["code"]).body if isinstance(f, ast.FunctionDef) and f.name == "main"]
            assert {a.arg for a in fn.args.args} == {v["variable"] for v in d["variables"]}
            for v in d["variables"]:
                src, field = v["value_selector"]
                assert src in ancestors[i] or src in ("sys", "conversation")
                if src in nodes and nodes[src]["data"]["type"] == "code":
                    assert field in nodes[src]["data"]["outputs"]
    for a,b in combinations(nodes.values(), 2):
        assert any(a["position"][k]+a[size] <= b["position"][k] or
                   b["position"][k]+b[size] <= a["position"][k]
                   for k,size in (("x","width"),("y","height"))), (a["data"]["title"],b["data"]["title"])


def package(phase="14E"):
    if not __debug__:
        raise RuntimeError("请勿使用 -O")
    application = build()
    name = "门店经营智能体-V2-14E-隔离验收"
    if phase == "15A":
        name = "门店经营智能体-V2-15A-Web联调"
        application["app"]["name"] = application["site"]["title"] = name
    elif phase != "14E":
        raise ValueError("未知阶段")
    verify(application)
    body = encode(application)
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for filename, data in (("manifest.yaml", encode(manifest(body))), ("app.yaml", body)):
            archive.writestr(ZipInfo(filename), data, compress_type=ZIP_DEFLATED)
    assert read(buf.getvalue()) == application
    folder = ROOT / phase
    folder.mkdir(exist_ok=True)
    files = {"app.yaml": body, name + ".ifpkg": buf.getvalue()}
    files["SHA256SUMS.txt"] = "".join(f"{sha256(b).hexdigest()}  {p}\n" for p,b in files.items()).encode()
    for path, data in files.items():
        out = folder/path
        if not out.exists():
            with out.open("xb") as stream:
                stream.write(data)
        if out.read_bytes() != data:
            raise FileExistsError(out)
    print(f"{phase}: 96 nodes, 95 edges, package verified")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["14E", "15A"], default="14E")
    package(parser.parse_args().phase)
