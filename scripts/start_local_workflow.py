"""本机独立工作流演示，不读取业务库，不连接外部模型或推送。"""
import os
from pathlib import Path
import sys
from datetime import date

import uvicorn


def configure(db, *, auth=False, redis_url=""):
    root = Path(__file__).resolve().parents[1]
    db.parent.mkdir(exist_ok=True)
    os.environ.update(
        AUTH_ENABLED=str(auth), REDIS_URL=redis_url,
        DATABASE_URL="sqlite:///" + db.as_posix(), SEED_STORES="240", SEED_DAYS="84",
        AUTO_SEED="true", SYNC_ENABLED="false", SCHEDULER_ENABLED="false",
        WECOM_WEBHOOK_URL="", DIFY_API_KEY="", DIFY_BASE_URL="",
        DASHSCOPE_API_KEY="", WORKFLOW_CLOUD_ENABLED="false", WORKFLOW_CHAT_KEY="",
        WORKFLOW_STAGE_KEYS="{}", WORKFLOW_DATASET_KEY="", WORKFLOW_TOOLS_KEY="",
    )
    sys.path.insert(0, str(root))


def main():
    root = Path(__file__).resolve().parents[1]
    db = root / "data" / "local_workflow.db"
    if "--today" in sys.argv:
        db = db.with_name(f"local_workflow_{date.today().isoformat()}.db")
    configure(db)
    print("本地工作流演示 http://127.0.0.1:8012/?mode=local#qa", flush=True)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8012, access_log=False)


if __name__ == "__main__":
    main()
