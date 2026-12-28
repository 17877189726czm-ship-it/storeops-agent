"""独立启动 14E；不使用 8013 的共享授权配置。"""
import json
import os
import sys

import uvicorn
from dotenv import dotenv_values
from start_dify_metrics import ROOT


def configure():
    config = dotenv_values(ROOT / ".env.dify-strict", interpolate=False)
    key = config.get("WORKFLOW_TOOLS_KEY", "")
    users = config.get("WORKFLOW_DIFY_USERS") or "{}"
    if not key or len(key) < 32 or any(
        key == dotenv_values(ROOT / f, interpolate=False).get("WORKFLOW_TOOLS_KEY")
        for f in (".env", ".env.dify-health", ".env.dify-metrics")
    ):
        raise RuntimeError("14E 需配置独立的高强度服务令牌")
    try:
        mapping = json.loads(users)
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError
    except ValueError:
        raise RuntimeError("请配置可信 Dify 用户与权限映射") from None
    db = ROOT / "data/local_workflow.db"
    if not db.is_file():
        raise RuntimeError("缺少只读演示数据库")
    os.environ.update(
        STOREOPS_SKIP_DOTENV="1", DATABASE_URL="sqlite:///" + db.as_uri() + "?mode=ro&uri=true",
        WORKFLOW_TOOLS_KEY=key, WORKFLOW_DIFY_USERS=users, WORKFLOW_SCOPE="region:华东",
        DIFY_BASE_URL="https://api.dify.ai/v1",
        WORKFLOW_DATASET_ID=config.get("WORKFLOW_DATASET_ID") or "",
        WORKFLOW_DATASET_KEY=config.get("WORKFLOW_DATASET_KEY") or "",
        AUTO_SEED="false", REDIS_URL="", SYNC_ENABLED="false", SCHEDULER_ENABLED="false",
        WORKFLOW_CLOUD_ENABLED="false", DIFY_API_KEY="", DASHSCOPE_API_KEY="", WECOM_WEBHOOK_URL="")
    sys.path.insert(0, str(ROOT))


if __name__ == "__main__":
    configure()
    uvicorn.run("app.dify_strict_gateway:app", host="127.0.0.1", port=8014, access_log=False)
