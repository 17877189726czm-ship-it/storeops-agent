"""由已审查的脱敏快照生成独立的 14B 草稿，不访问 Dify 或任何密钥。"""
from copy import deepcopy
from graphlib import TopologicalSorter
from hashlib import sha256
from io import BytesIO
from itertools import combinations
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

import yaml


ROOT = Path(__file__).resolve().parents[1] / "backups" / "dify"
BASE = ROOT / "13H-6247c6992d" / "app.yaml"
DEST = ROOT / "14B"
SOURCE_HASH = "8c68065c8601d98ba60422f45fff6060550e016550720871b4fe903a54caf4b2"
PACKAGE = "门店经营智能体-V2-14B-验收.ifpkg"


def source():
    raw = BASE.read_bytes()
    if sha256(raw).hexdigest() != SOURCE_HASH:
        raise ValueError("输入与已审查的脱敏快照不符，请先核对文件")
    return yaml.safe_load(raw)


def move(node, x, y):
    node["position"] = dict(x=x, y=y)
    node["positionAbsolute"] = dict(x=x, y=y)
    node["selected"] = node["data"]["selected"] = False


def edge(a, b, handle):
    return dict(id=f"{a['id']}-{handle}-{b['id']}-target", source=a["id"], target=b["id"],
                sourceHandle=handle, targetHandle="target", type="custom", zIndex=0, selected=False,
                data=dict(isInIteration=False, isInLoop=False, sourceType=a["data"]["type"],
                          targetType=b["data"]["type"]))


def build():
    app = source()
    app["site"]["title"] = app["app"]["name"] = "门店经营智能体-V2-14B-验收"
    w = app["workflow"]
    w["environment_variables"] = [v for v in w["environment_variables"]
                                  if v["name"] in ("API_BASE_URL", "API_TOKEN")]
    graph = w["graph"]
    nodes, edges = graph["nodes"], graph["edges"]
    index = {}
    for n in nodes:
        d = n["data"]
        name = d["title"].split("-")[0]
        if name in ("12C", "12D"):
            name += "-" + d["title"][4:7]
        if name in index:
            raise ValueError(name)
        index[name] = n
    index["12C-13F"]["data"]["title"] = "12C-13F库存记忆构建"
    index["12C-13G"]["data"]["title"] = "12C-13G复盘记忆构建"

    # 成功路径从左向右排列，参数错误与运行异常分置于下方。
    for x, name in enumerate(["用户输入", "12A", "12B", "01", "02", "03", "04"]):
        move(index[name], x * 320, 1700)
    for name, x, y in [("12E", 6, 3350), ("03B", 7, 3350), ("03C", 6, 3560),
                       ("03D", 6, 3750), ("03E", 6, 3940), ("03F", 6, 4280),
                       ("04E", 7, 3100)]:
        move(index[name], x * 320, y)
    for x, name in enumerate(["10A", "10B", "10C", "10D", "10E"], 7):
        move(index[name], x * 320, 2100)
    move(index["10F"], 3200, 2280)
    for row, letter in enumerate("BCDEFGH"):
        k = "13" + letter
        y = (row if letter != "H" else 7) * 550 - 1200
        path = [k + "1", k + "2", k, k + "3", "12C-" + k, "12D-" + k, k + "4"]
        for x, name in enumerate(path, 7):
            if name in index:
                move(index[name], x * 320, y)
        move(index[k + "5"], 2880, y + 230)
    graph["viewport"] = dict(x=40, y=30, zoom=0.28)

    protected = ["01", "10D"] + ["13" + c for c in "BCDEFGH"]
    for j, name in enumerate(protected):
        n = index[name]
        d = n["data"]
        d["error_strategy"] = "fail-branch"
        if d["type"] == "http-request":
            d["headers"] = "\n".join(dict.fromkeys(d["headers"].splitlines()))
            d["timeout"] = dict(max_connect_timeout=5, max_read_timeout=25 if name in ("13G", "13H") else 15,
                                max_write_timeout=5)
            d["retry_config"] = dict(retry_enabled=True, max_retries=1, retry_interval=1000)
            message = "经营服务暂时无法完成请求。请稍后带上门店或区域及日期重试。若持续失败，请联系管理员。"
        elif name == "01":
            message = "暂时无法识别本次问题。请稍后重新输入完整的经营问题。"
        else:
            message = "暂时无法生成制度解答。请稍后重新提问，或向区域运营核对制度原文。"
        normal, = [e for e in edges if e["source"] == n["id"]]
        normal.update(edge(n, next(x for x in nodes if x["id"] == normal["target"]), "success-branch"))
        clear, reply = deepcopy(index["12E"]), deepcopy(index["04E"])
        clear["id"], reply["id"] = str(1800000000000 + 2*j), str(1800000000001 + 2*j)
        clear["data"]["title"] = f"14B-{name}失败清理记忆"
        reply["data"].update(title=f"14B-{name}服务异常回复", answer=message)
        reply["height"] = 165
        x, y = n["position"]["x"], n["position"]["y"]
        offset = 450 if name == "01" else 230
        move(clear, x + 320, y + offset)
        move(reply, x + 640, y + offset)
        nodes.extend([clear, reply])
        edges.extend([edge(n, clear, "fail-branch"), edge(clear, reply, "source")])
    return app


def encode(data):
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=4096).encode()


def verify(app):
    """检查导出图与原图的差异，失败路径不应重新进入业务分支。"""
    original = source()["workflow"]["graph"]
    workflow = app["workflow"]
    graph = workflow["graph"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    edges = graph["edges"]
    assert len(nodes) == len(graph["nodes"]) == 91
    assert len({e["id"] for e in edges}) == len(edges) == 90
    outgoing = {i: {} for i in nodes}
    parents = {i: set() for i in nodes}
    for e in edges:
        s, t, port = e["source"], e["target"], e["sourceHandle"]
        assert port not in outgoing[s] and t in nodes
        outgoing[s][port] = t
        parents[t].add(s)
    assert len(tuple(TopologicalSorter(parents).static_order())) == len(nodes)
    assert all(len(parents[i]) == int(n["data"]["type"] != "start") for i, n in nodes.items())
    for a, b in combinations(nodes.values(), 2):
        assert any(a["position"][k] + a[d] <= b["position"][k] or
                   b["position"][k] + b[d] <= a["position"][k]
                   for k, d in (("x", "width"), ("y", "height"))), (a["id"], b["id"])
    for e in original["edges"]:
        ports = outgoing[e["source"]]
        port = "success-branch" if "fail-branch" in ports else e["sourceHandle"]
        assert ports[port] == e["target"]
    blank, = [i for i,n in nodes.items() if n["data"]["title"].startswith("12A-")]
    assert "blank" in nodes[blank]["data"]["outputs"]
    for n in original["nodes"]:
        i, data = n["id"], nodes[n["id"]]["data"]
        if data["type"] == "code":
            assert data["code"] == n["data"]["code"]
        if data["type"] not in ("llm", "http-request"):
            continue
        assert data["error_strategy"] == "fail-branch"
        assert set(outgoing[i]) == {"success-branch", "fail-branch"}
        clear = outgoing[i]["fail-branch"]
        item, = nodes[clear]["data"]["items"]
        assert item["variable_selector"] == ["conversation", "biz_memory"]
        assert item["operation"] == "over-write" and item["value"] == [blank, "blank"]
        reply = outgoing[clear]["source"]
        assert not outgoing[reply] and nodes[reply]["data"]["type"] == "answer"
        assert "{{" not in nodes[reply]["data"]["answer"]
        if data["type"] == "http-request":
            assert data["url"].startswith("{{#env.API_BASE_URL#}}/api/tools/")
            assert data["authorization"]["config"]["api_key"] == "{{#env.API_TOKEN#}}"
            assert data["ssl_verify"] and min(data["timeout"].values()) > 0
            assert data["headers"].count("ngrok-skip-browser-warning") == 1
    assert {v["name"]: v["value"] for v in workflow["environment_variables"]} == {"API_TOKEN":"", "API_BASE_URL":""}


def main():
    if not __debug__:
        raise RuntimeError("请启用 Python 断言执行验收")
    app = build()
    verify(app)
    raw = encode(app)
    manifest = dict(apps=[dict(path="app.yaml", size=len(raw), sha256=sha256(raw).hexdigest())],
                    format="dify.app", format_version=2)
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for filename, content in (("manifest.yaml", encode(manifest)), ("app.yaml", raw)):
            z.writestr(ZipInfo(filename), content, compress_type=ZIP_DEFLATED)
    with ZipFile(buf) as z:
        if z.testzip() or yaml.safe_load(z.read("app.yaml")) != app or yaml.safe_load(z.read("manifest.yaml")) != manifest:
            raise ValueError("应用包回读校验失败")
    DEST.mkdir(parents=True, exist_ok=True)
    files = {PACKAGE: buf.getvalue(), "app.yaml": raw}
    files["SHA256SUMS.txt"] = "".join(f"{sha256(b).hexdigest()}  {k}\n" for k, b in files.items()).encode()
    for name, content in files.items():
        dest = DEST / name
        if dest.exists() and dest.read_bytes() != content:
            raise FileExistsError(f"已有不同内容，未覆盖 {dest}")
    for name, content in files.items():
        if not (DEST / name).exists():
            (DEST / name).write_bytes(content)
    print(DEST / PACKAGE)


if __name__ == "__main__":
    main()
