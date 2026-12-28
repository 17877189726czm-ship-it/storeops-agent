"""本地 Dify 问数网关，仅使用独立演示库和独立令牌。"""
import os
from pathlib import Path
import secrets
import sys

import uvicorn
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def configure():
    db = ROOT / "data/local_workflow.db"
    if not db.is_file():
        raise RuntimeError("请先使用 scripts/start_local_workflow.py 初始化本机演示库")
    path = ROOT / ".env.dify-metrics"
    if not path.exists():
        with path.open("x", encoding="utf-8") as stream:
            stream.write("WORKFLOW_TOOLS_KEY=" + secrets.token_hex(32) + "\n")
    key = dotenv_values(path, interpolate=False).get("WORKFLOW_TOOLS_KEY")
    if not key or len(key) < 32:
        raise RuntimeError("请检查 .env.dify-metrics 中的独立令牌")
    os.environ.update(
        DATABASE_URL="sqlite:///" + db.as_uri() + "?mode=ro&uri=true",
        WORKFLOW_TOOLS_KEY=key, WORKFLOW_SCOPE="region:华东",
        AUTO_SEED="false", REDIS_URL="", SYNC_ENABLED="false", SCHEDULER_ENABLED="false",
        WORKFLOW_CLOUD_ENABLED="false", DIFY_API_KEY="", DASHSCOPE_API_KEY="", WECOM_WEBHOOK_URL="")
    sys.path.insert(0, str(ROOT))


if __name__ == "__main__":
    configure()
    uvicorn.run("app.dify_metrics_gateway:app", host="127.0.0.1", port=8013, access_log=False)
