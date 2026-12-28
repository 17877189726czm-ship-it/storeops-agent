"""离线核对 14E 候选包与严格网关，不依赖真实用户、网关密钥或模型。"""
import os
import secrets
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from build_dify_14e import build, verify, read
from check_dify_phase14 import run


def main():
    if not __debug__:
        raise RuntimeError("请勿关闭断言")
    root = Path(__file__).resolve().parents[1]
    package, = (root / "backups/dify/14E").glob("*.ifpkg")
    candidate = read(package.read_bytes())
    verify(candidate)
    assert build() == candidate
    db = root / "data/local_workflow.db"
    assert db.is_file()
    key = secrets.token_hex(32)
    os.environ.update(STOREOPS_SKIP_DOTENV="1", WORKFLOW_TOOLS_KEY=key,
                      WORKFLOW_DIFY_USERS='{"test-ops":"region:华东"}',
                      WORKFLOW_SCOPE="region:华东", WORKFLOW_DATASET_KEY="",
                      DATABASE_URL="sqlite:///" + db.as_uri() + "?mode=ro&uri=true",
                      AUTO_SEED="false", REDIS_URL="", SYNC_ENABLED="false", SCHEDULER_ENABLED="false")
    sys.path.insert(0, str(root))
    from app.dify_strict_gateway import app
    with TestClient(app, base_url="http://testserver/api/tools/") as c:
        c.headers["X-Dify-User"] = "test-ops"
        run(c, key)
        assert c.post("knowledge", json={"query":"门店审批规则"}).status_code == 503
        del c.headers["X-Dify-User"]
        assert c.get("health").status_code == 403
    print("14E 严格网关与包回读通过")


if __name__ == "__main__":
    main()
