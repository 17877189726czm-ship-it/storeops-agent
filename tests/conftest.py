"""pytest 公共夹具：使用独立的临时 SQLite 库与最小演示数据，不触碰开发库。"""
from __future__ import annotations

import os
import pathlib
import tempfile

_TMP = pathlib.Path(tempfile.mkdtemp(prefix="storeops_test_"))
os.environ["STOREOPS_SKIP_DOTENV"] = "1"
os.environ["WORKFLOW_DIFY_USERS"] = "{}"
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["DB_BACKEND"] = "sqlite"
os.environ["AUTH_ENABLED"] = "false"
os.environ["REDIS_URL"] = ""
os.environ["DIFY_BASE_URL"] = ""
os.environ["DIFY_API_KEY"] = ""
os.environ["DIFY_CHATFLOW_KEY"] = ""
os.environ["DIFY_CHATFLOW_GRANTS"] = "{}"
os.environ["DIFY_CHATFLOW_DEMO_DAY"] = ""
os.environ["WORKFLOW_CHAT_KEY"] = ""
os.environ["WORKFLOW_STAGE_KEYS"] = "{}"
os.environ["WORKFLOW_DATASET_KEY"] = ""
os.environ["WORKFLOW_TOOLS_KEY"] = ""
os.environ["DASHSCOPE_API_KEY"] = ""
os.environ["WECOM_WEBHOOK_URL"] = ""
os.environ["SYNC_ENABLED"] = "false"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["SCHEDULER_USE_LLM"] = "false"
os.environ["AUTO_SEED"] = "true"
os.environ["SEED_STORES"] = "24"
os.environ["SEED_DAYS"] = "42"
os.environ["SEED_RANDOM_SEED"] = "42"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    """启动完整应用（含 lifespan：建表 + 种子数据 + 诊断回填）。"""
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db(client):
    from app.database import SessionLocal

    with SessionLocal() as session:
        yield session


@pytest.fixture(scope="session")
def latest_date(client):
    from app.database import SessionLocal
    from app.services.metrics import get_latest_date

    with SessionLocal() as session:
        return get_latest_date(session)


@pytest.fixture(scope="session")
def any_store(client):
    """任取一家已入库门店（dict 形式：id / name / region / city）。"""
    from app.database import SessionLocal
    from app.models import Store

    from sqlalchemy import select

    with SessionLocal() as session:
        st = session.scalars(select(Store).order_by(Store.id)).first()
        return {"id": st.id, "name": st.name, "region": st.region, "city": st.city}
