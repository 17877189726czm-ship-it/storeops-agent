"""Run only the Dify connectivity probe with isolated credentials."""
import os
from pathlib import Path
import secrets
import sys

import uvicorn
from dotenv import dotenv_values


def main():
    root = Path(__file__).resolve().parents[1]
    path = root / ".env.dify-health"
    if not path.exists():
        with path.open("x", encoding="utf-8") as f:
            f.write("WORKFLOW_TOOLS_KEY=" + secrets.token_hex(32) + "\nWORKFLOW_SCOPE=region:华东\n")
    values = dotenv_values(path)
    if not values.get("WORKFLOW_TOOLS_KEY") or values.get("WORKFLOW_SCOPE") != "region:华东":
        raise RuntimeError("Invalid health probe configuration")
    os.environ.update(WORKFLOW_TOOLS_KEY=values["WORKFLOW_TOOLS_KEY"],
                      WORKFLOW_SCOPE=values["WORKFLOW_SCOPE"], DATABASE_URL="sqlite:///:memory:")
    sys.path.insert(0, str(root))
    uvicorn.run("app.dify_gateway:app", host="127.0.0.1", port=8011, access_log=False)


if __name__ == "__main__":
    main()
