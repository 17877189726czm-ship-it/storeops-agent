"""FastAPI 应用入口：生命周期内完成建表、演示数据初始化与最近 7 日诊断补齐。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from . import auth, monitoring
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from .api import knowledge_admin
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, InterfaceError, DisconnectionError, TimeoutError as PoolTimeout

from .models import DailyMetric
from .services.sync import SyncRequest, run_sync

from .api import chatflow_actions, diagnosis, overview, qa, review, schedule, scheduler, system, sync, tools, workflows
from .config import BASE_DIR, settings
from .cache import cache
from .database import SessionLocal, get_db, init_db
from .seed import seed_database, seed_reference
from .services.diagnosis import ensure_diagnosis_backfill
from .services.scheduler import scheduler_service
from .api import store_notices

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """应用启动：建表 → 首次运行生成演示数据 → 补齐最近 7 天诊断记录（幂等）。"""
    init_db()
    if settings.sync_enabled:
        with SessionLocal() as db:
            if db.scalar(select(DailyMetric.id).where(DailyMetric.source != "HTTP").limit(1)) is not None:
                raise RuntimeError("接入模式需要独立数据库，请使用 scripts/start_demo.py")
            seed_reference(db)
            db.commit()
        for task in run_sync(SyncRequest()):
            print("[sync]", task)
        with SessionLocal() as db:
            if db.scalar(select(DailyMetric.id).where(DailyMetric.source == "HTTP").limit(1)) is None:
                raise RuntimeError("同步未取得 POS 数据，请检查独立数据库、上游和凭据")
            ensure_diagnosis_backfill(db, days=7)
    elif settings.auto_seed:
        with SessionLocal() as db:
            info = seed_database(
                db,
                num_stores=settings.seed_stores,
                days=settings.seed_days,
                seed=settings.seed_random_seed,
            )
            if not info.get("skipped"):
                print(f"[seed] 已生成演示数据：{info['stores']} 家门店 / {info['metrics']} 条日指标 / {info['start']} ~ {info['end']}")
        with SessionLocal() as db:
            ensure_diagnosis_backfill(db, days=7)
    # 每日定时任务：自动诊断最新营业日 + 生成集团日报复盘（SCHEDULER_ENABLED=false 时不启动）
    if settings.scheduler_enabled:
        scheduler_service.start()
        print(
            f"[scheduler] 定时任务已启用：每日 {settings.scheduler_hour:02d}:{settings.scheduler_minute:02d}"
            f" ({settings.scheduler_timezone}) 执行诊断 + 集团日报复盘"
        )
    try:
        yield
    finally:
        scheduler_service.shutdown()


app = FastAPI(
    title=f"{settings.app_name} API",
    description="连锁餐饮集团门店经营智能体：问数—诊断—排班—复盘（FastAPI + SQLAlchemy + 通义千问/Dify + 企业微信）",
    version="1.0.0",
    lifespan=lifespan,
    dependencies=[Depends(auth.guard)],
)

app.add_middleware(monitoring.TraceMiddleware)
app.add_middleware(auth.PrivateResponseMiddleware)


@app.get(monitoring.PATH, include_in_schema=False)
def monitor(trace_id: str | None = Query(None, pattern="^[a-f0-9]{32}$"), db=Depends(get_db)):
    if not settings.auth_enabled or getattr(db.info.get("account"), "role", None) != "admin":
        raise HTTPException(403, "仅限已登录管理员")
    info = cache.info()
    return dict(**monitoring.snapshot(trace_id), backend=info["backend"],
                redis_error=info["redis_error"], redis_configured=info["redis_configured"])


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if getattr(request.scope.get("route"), "path", None) == "/api/auth/login":
        return JSONResponse({"detail": "账号或密码格式不正确"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def unexpected_error(request, exc):
    trace_id = getattr(request.state, "trace_id", None)
    headers = {"Cache-Control": "no-store"}
    if trace_id:
        headers["X-Trace-ID"] = trace_id
    return JSONResponse({"detail": "服务异常，请稍后重试。"}, status_code=500, headers=headers)


@app.exception_handler(OperationalError)
@app.exception_handler(InterfaceError)
@app.exception_handler(DisconnectionError)
@app.exception_handler(PoolTimeout)
async def database_unavailable(request, exc):
    monitoring.error(exc)
    # 错误可能发生在提交阶段，不能向用户保证写入失败，也不自动重试。
    detail = "数据服务暂时不可用，请稍后重试。"
    if request.method not in ("GET", "HEAD"):
        detail = "数据服务暂时不可用，未能确认操作结果。如涉及保存或推送，请先核对记录。"
    return JSONResponse({"detail": detail}, status_code=503, headers={"Cache-Control":"no-store"})


# 仅免登录演示允许任意来源。认证页面与 API 同源。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[] if settings.auth_enabled else ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(knowledge_admin.router)
app.include_router(system.router)
app.include_router(sync.router)
app.include_router(tools.router)
app.include_router(workflows.router)
app.include_router(chatflow_actions.router)
app.include_router(store_notices.router)
app.include_router(overview.router)
app.include_router(qa.router)
app.include_router(diagnosis.router)
app.include_router(schedule.router)
app.include_router(review.router)
app.include_router(scheduler.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/readyz", include_in_schema=False)
def readiness(db=Depends(get_db)) -> Response:
    """只暴露就绪状态，检查业务表与配置的缓存，不触发模型调用。"""
    try:
        db.execute(select(DailyMetric.id).limit(1)).first()
        ready = cache.ready()
    except Exception:
        ready = False
    return Response(status_code=204 if ready else 503, headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    """返回前端单页应用。"""
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)
