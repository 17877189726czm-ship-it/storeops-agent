"""从本项目 14B 云端导出包生成脱敏快照，保留云端图，不执行节点代码。"""
import sys
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import yaml
from check_dify_14c import ROOT, check


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(raw):
    with ZipFile(BytesIO(raw)) as z:
        require(sorted(z.namelist()) == ["app.yaml", "manifest.yaml"] and
                all(i.file_size < 4000000 for i in z.infolist()), "包结构异常")
        body = z.read("app.yaml")
        require(yaml.safe_load(z.read("manifest.yaml")) == manifest(body), "包清单不匹配")
        return yaml.safe_load(body)


def manifest(body):
    return dict(format="dify.app", format_version=2,
                apps=[dict(path="app.yaml", size=len(body), sha256=sha256(body).hexdigest())])


def encode(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=4096).encode()


def routes(graph):
    return Counter((e["source"], e["sourceHandle"], e["target"], e["targetHandle"])
                   for e in graph["edges"])


def main(source):
    original = source.read_bytes()
    app = read(original)
    base = ROOT / "backups/dify/14B"
    ref = read(next(base.glob("*.ifpkg")).read_bytes())
    w = app["workflow"]
    g = w["graph"]
    old = ref["workflow"]["graph"]
    for v in w["environment_variables"]:
        require(v["name"] == "API_BASE_URL" or not v["value"], "请重新导出且不勾选 Secret")
        v["value"] = ""
    for n in g["nodes"]:
        d = n["data"]
        if d["type"] == "knowledge-retrieval":
            d["dataset_ids"] = []
        if d["type"] == "answer":
            require("debug" not in d["answer"].lower(), "回复中包含调试引用")
    # 限定本次导出允许的差异。任何新增业务字段都需人工审查。
    expected = routes(old)
    extra = Counter((s, "source", t, h) for s, port, t, h in expected if port == "success-branch")
    require(routes(g) in (expected, expected + extra), "路由与已验收版本不一致")
    require(len(g["nodes"]) == len(old["nodes"]) == 91, "节点数量异常")
    for graph in (g, old):
        for n in graph["nodes"]:
            require(set(n) <= {"id","data","height","width","position","positionAbsolute","selected",
                               "sourcePosition","targetPosition","type","zIndex","measured","dragging"},
                    "节点含未审核字段")
    require({n["id"]: n["data"] for n in g["nodes"]} ==
            {n["id"]: n["data"] for n in old["nodes"]}, "节点内容变化")
    require(not w["features"]["file_upload"]["enabled"] and
            not w["features"]["retriever_resource"]["enabled"], "功能开关变化")
    for k in ["file_upload", "retriever_resource"]:
        ref["workflow"]["features"][k] = w["features"][k]
    ref["workflow"]["graph"] = g
    require(ref == app, "应用或变量内容变化")
    body = encode(app)
    import re
    require(not re.search(rb"https?://|ngrok-free|trycloudflare|127\.0\.0\.1|FASTAPI_TOKEN|"
                          rb"Bearer\s+[\w.-]{12,}|(?:sk-|app-)[\w-]{20,}|[\w.+-]+@[\w.-]+\.[a-z]{2,}",
                          body, re.I), "检测到地址或凭据特征")
    require(all(b"marketplace_plugin_unique_identifier" in line for line in body.splitlines()
                if re.search(rb"[a-fA-F0-9]{48,}", line)), "发现未知长串")
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for name, data in [("manifest.yaml", encode(manifest(body))), ("app.yaml", body)]:
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    payload = buf.getvalue()
    require(read(payload) == app, "回读失败")
    check(BytesIO(payload))
    dest = ROOT / "backups/dify/14C"
    dest.mkdir(exist_ok=True)
    files = {"门店经营智能体-V2-14C-脱敏备份.ifpkg": payload, "app.yaml": body,
             "来源.sha256": (sha256(original).hexdigest()+"\n").encode()}
    files["SHA256SUMS.txt"] = "".join(f"{sha256(v).hexdigest()}  {k}\n" for k,v in files.items()).encode()
    for name, data in files.items():
        target = dest / name
        if not target.exists():
            with target.open("xb") as f:
                f.write(data)
        require(target.read_bytes() == data, "目标文件已有不同内容")
    print(len(g["nodes"]), len(g["edges"]), len(expected))


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except yaml.YAMLError:
        raise SystemExit("YAML 解析失败") from None
