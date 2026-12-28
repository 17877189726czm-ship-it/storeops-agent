"""独立的 Dify 服务入口。仅信任持有独立服务令牌的调用方传入的系统用户标识。"""
import re

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.api.tools import authorize
from app.config import settings
from app.database import get_db
from app.dify_metrics_gateway import app as metrics
from app.models import Store
from app.services.workflow_gateway import retrieve


def user_scope(request: Request, token=Depends(HTTPBearer(auto_error=False)), db=Depends(get_db)):
    ceiling = authorize(token)
    ids = request.headers.getlist("x-dify-user")
    if len(ids) != 1 or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", ids[0]):
        raise HTTPException(403, "缺少可信用户标识")
    grant = settings.workflow_dify_users.get(ids[0], "")
    if ceiling == {"type": "region", "value": "华东"}:
        if grant == "region:华东":
            return ceiling
        if re.fullmatch(r"store:S[0-9]{4}", grant):
            shop = db.get(Store, grant[6:])
            if shop and shop.region == ceiling["value"]:
                return {"type": "store", "value": shop.id}
    raise HTTPException(403, "当前用户未授权")


async def require_store(request: Request, scope=Depends(user_scope)):
    if scope["type"] == "store" and request.method == "POST":
        body = await request.json()
        if (not isinstance(body, dict) or body.get("store_id") != scope["value"]
                or request.url.path.endswith("/metrics/rank")):
            raise HTTPException(403, "仅可查询授权门店")


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(metrics.router, dependencies=[Depends(require_store)])
app.dependency_overrides[authorize] = user_scope


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500)


@app.post("/api/tools/knowledge")
def knowledge(payload: Question, scope=Depends(user_scope)):
    if (not settings.workflow_dataset_key or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", settings.workflow_dataset_id)
            or settings.dify_base_url.rstrip("/") not in ("https://api.dify.ai", "https://api.dify.ai/v1")):
        raise HTTPException(503, "知识库暂不可用")
    try:
        rows = retrieve(payload.query)
        if any(not isinstance(r[k], str) or not r[k].strip()
               for r in rows for k in ("title", "snippet")):
            raise ValueError
        return {"records": [{"title": r["title"], "content": r["snippet"]} for r in rows]}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(502, "知识检索服务异常") from None
