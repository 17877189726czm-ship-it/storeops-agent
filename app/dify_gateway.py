from fastapi import FastAPI

from app.api.tools import health


app = FastAPI(
    title="门店经营智能体-Dify专用服务",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)


# 当前阶段只开放健康检查接口
app.get(
    "/api/tools/health"
)(health)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8011,
        access_log=False
    )