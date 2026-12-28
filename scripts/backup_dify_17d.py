"""仅接收已审查的 15A 云端导出结构，生成只写一次的 17D 脱敏快照。"""
import json
import re
import sys
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from backup_dify_14c import ROOT, encode, manifest, read, require
from check_phase17d import binding_check

BASE_HASH = "1d8b39d68daccc47bccfcc57f12db1b11927ab6e1849b8b075778fd7765f1839"


def sanitize(app, ref):
    w = app["workflow"]
    graph = w["graph"]
    for var in w["environment_variables"]:
        var["value"] = ""
    for var in w["conversation_variables"]:
        var["value"] = "{}"
    # 只允许本次已复核过的云端元数据和同目标出口差异。
    expected = deepcopy(ref)
    expected["site"]["title"] = "门店经营智能体-V2-14E-隔离验收"
    base = expected["workflow"]
    limits = w["features"]["file_upload"]["fileUploadConfig"]
    require(all(re.fullmatch("[a-z_]+_limit", k) and type(v) is int and 0 <= v <= 10000
                for k,v in limits.items()), "上传配置异常")
    base["features"]["file_upload"]["fileUploadConfig"] = limits
    view = graph["viewport"]
    require(set(view) == {"x","y","zoom"} and all(type(v) in (float,int) for v in view.values()),
            "视图配置异常")
    base["graph"]["viewport"] = view
    edges = base["graph"]["edges"]
    extra = []
    for edge in edges:
        if edge["sourceHandle"] == "success-branch":
            extra.append(dict(edge, sourceHandle="source",
                              id=edge["source"]+"-source-"+edge["target"]+"-target"))
            extra[-1].pop("selected", None)
    def ordered(items):
        return sorted(items, key=lambda x: x["id"])
    require(ordered(graph["edges"]) in (ordered(edges), ordered(edges + extra)), "存在未审核的连线变化")
    base["graph"]["edges"] = graph["edges"]
    require(app == expected, "出现未审核的应用或节点差异")
    counts = binding_check(w)
    body = encode(app)
    require(not re.search(rb"https?://|ngrok-free|trycloudflare|127\.0\.0\.1|Bearer\s+[\w.-]{12,}|"
                          rb"(?:sk-|app-)[\w-]{20,}|[\w.+-]+@[\w.-]+\.[a-z]{2,}", body, re.I),
            "存在地址或凭据特征")
    require(all(b"marketplace_plugin_unique_identifier" in line for line in body.splitlines()
                if re.search(rb"[a-fA-F0-9]{48,}", line)), "发现未知长串")
    return body, counts, len(graph["edges"]) - len(edges)


def backup(source):
    root = ROOT / "backups/dify"
    baseline = next((root/"15A").glob("*.ifpkg")).read_bytes()
    require(sha256(baseline).hexdigest() == BASE_HASH, "基准包变化")
    require(source.stat().st_size <= 8000000, "源文件过大")
    raw = source.read_bytes()
    digest = sha256(raw).hexdigest()
    app = read(raw)
    body, counts, extra = sanitize(app, read(baseline))
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for name, data in [("manifest.yaml", encode(manifest(body))), ("app.yaml", body)]:
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    payload = buf.getvalue()
    require(read(payload) == app, "回读不一致")
    graph = app["workflow"]["graph"]
    report = dict(source_sha256=digest, baseline_sha256=BASE_HASH,
                  package_sha256=sha256(payload).hexdigest(), nodes=len(graph["nodes"]),
                  edges=len(graph["edges"]), same_target_source_edges=extra,
                  bindings=counts, total_bindings=sum(counts.values()), static_check="pass")
    dest = root/"17D"/digest[:12]
    dest.mkdir(parents=True, exist_ok=True)
    files = {"门店经营智能体-V2-17D-脱敏备份.ifpkg":payload, "app.yaml":body,
             "audit.json":(json.dumps(report, indent=2)+"\n").encode()}
    files["SHA256SUMS.txt"] = "".join(f"{sha256(v).hexdigest()}  {k}\n" for k,v in files.items()).encode()
    for name, content in files.items():
        path = dest/name
        if not path.exists():
            with path.open("xb") as f:
                f.write(content)
        require(path.read_bytes() == content, "目标已有不同内容")
    require(source.read_bytes() == raw, "源包已变化")
    print(dest, report)


if __name__ == "__main__":
    try:
        backup(Path(sys.argv[1]))
    except Exception as exc:
        raise SystemExit("备份未通过，请核对导出结构和基准包 " + type(exc).__name__) from None
