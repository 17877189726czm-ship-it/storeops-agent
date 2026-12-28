"""数据库连接与会话管理（SQLAlchemy 2.x，兼容 MySQL 8 与 SQLite）。"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    """ORM 基类。"""


def _create_engine():
    """按数据库类型创建引擎：SQLite 用于零配置演示，MySQL 用于正式演示/部署。"""
    url = settings.resolved_database_url
    if url.startswith("sqlite"):
        eng = create_engine(
            url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
            future=True,
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            # WAL 提升并发读写；演示环境足够
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        return eng

    # MySQL：连接池 + 掉线重连，适配多门店并发查询
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=settings.mysql_pool_size,
        max_overflow=settings.mysql_max_overflow,
        pool_timeout=settings.mysql_pool_timeout,
        pool_use_lifo=True,
        connect_args={"connect_timeout": 5, "read_timeout": settings.mysql_io_timeout,
                      "write_timeout": settings.mysql_io_timeout},
        future=True,
    )


engine = _create_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def init_db() -> None:
    """建表（幂等）。导入 models 以注册所有 ORM 映射。"""
    from . import models, sync_models  # noqa: F401  （确保模型已注册到 Base.metadata）

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入：每个请求一个会话，结束后关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
