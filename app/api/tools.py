"""外部工具必须配置令牌和服务端固定范围。"""
from secrets import compare_digest

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..services.tool_executor import Params, TOOLS, execute

router = APIRouter(prefix="/api/tools",tags=["tools"])


def authorize(token: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
    key = settings.workflow_tools_key
    if not key or not token or not compare_digest(token.credentials.encode(),key.encode()):
        raise HTTPException(401,"无效工具凭据")
    kind,_,value = settings.workflow_scope.partition(":")
    if not (settings.workflow_scope == "group" or (kind in ("store","region") and value.strip())):
        raise HTTPException(403,"未配置工具数据范围")
    return {"type":kind,"value":value}


@router.get("/health",operation_id="tools_health")
def health(scope=Depends(authorize)):
    return {"ok":True,"scope_type":scope["type"]}


def handler(name):
    def call(payload: Params, scope=Depends(authorize), db: Session=Depends(get_db)):
        try:
            return {"success":True,"data":execute(db,name,payload,scope)}
        except PermissionError as exc:
            raise HTTPException(403,str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
    return call


for name in TOOLS:
    router.add_api_route("/"+name, handler(name), methods=["POST"], operation_id=name.replace("/","_"),
                         summary="门店经营 · "+name)
