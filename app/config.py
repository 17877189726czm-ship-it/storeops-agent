"""应用配置：全部通过环境变量 / .env 覆盖，不硬编码任何密钥。"""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """全局配置。字段名即环境变量名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "门店经营智能体"
    host: str = "127.0.0.1"
    port: int = 8000
    debug: bool = False

    # 外部数据接入，默认关闭，防止演示源写入已有业务库
    sync_enabled: bool = False
    sync_demo: bool = False
    pos_url: str = Field(default="http://127.0.0.1:8001", repr=False, exclude=True)
    inventory_url: str = Field(default="http://127.0.0.1:8002", repr=False, exclude=True)
    sync_api_key: str = Field(default="", repr=False, exclude=True)
    pos_minutes: int = Field(5, ge=1, le=1440)
    inventory_minutes: int = Field(15, ge=1, le=1440)
    diagnosis_minutes: int = Field(15, ge=1, le=1440)

    # ---------- 数据层 ----------
    # auto: 填了 MYSQL_USER + MYSQL_PASSWORD 走 MySQL，否则回退 SQLite；也可显式 mysql / sqlite
    db_backend: str = "auto"
    database_url: str = Field(default="", repr=False, exclude=True)
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = ""
    mysql_password: str = Field(default="", repr=False, exclude=True)
    mysql_db: str = "store_ops_demo"
    mysql_pool_size: int = Field(10, ge=1, le=128)
    mysql_max_overflow: int = Field(20, ge=0, le=128)
    mysql_pool_timeout: int = Field(10, ge=1, le=120)
    mysql_io_timeout: int = Field(30, ge=1, le=600)
    sqlite_path: str = ""

    # ---------- 缓存 ----------
    redis_url: str = Field(default="", repr=False, exclude=True)
    redis_max_connections: int = Field(32, ge=1, le=512)
    auth_enabled: bool = False
    square_qa_grants: dict[str, list[str]] = Field(default_factory=dict, repr=False, exclude=True)
    auth_session_minutes: int = Field(480, ge=1, le=1440)
    cache_namespace: str = Field("storeops", pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    cache_ttl_seconds: int = 120

    # ---------- 大模型 ----------
    dify_base_url: str = Field(default="", repr=False, exclude=True)
    dify_api_key: str = Field(default="", repr=False, exclude=True)
    dify_app_type: str = "auto"  # auto | workflow | chat
    dify_timeout: float = 45.0
    dify_chatflow_key: str = Field(default="", repr=False, exclude=True)
    dify_chatflow_grants: dict[str, str] = Field(default_factory=dict, repr=False, exclude=True)
    dify_chatflow_demo_day: str = ""
    workflow_tools_key: str = Field(default="", repr=False, exclude=True)
    workflow_dify_users: dict[str, str] = Field(default_factory=dict, repr=False, exclude=True)  # 仅供独立 14E 网关使用
    workflow_cloud_enabled: bool = False
    workflow_attempts: int = Field(default=2, ge=1, le=3)
    workflow_timeout: float = Field(default=12, gt=0, le=60)
    workflow_scope: str = ""  # 固定 group / region:华东 / store:S0001
    workflow_chat_key: str = Field(default="", repr=False, exclude=True)
    workflow_stage_keys: dict[str, str] = Field(default_factory=dict, repr=False, exclude=True)
    workflow_dataset_id: str = ""
    workflow_dataset_key: str = Field(default="", repr=False, exclude=True)
    llm_trust_env: bool = False
    dashscope_api_key: str = Field(default="", repr=False, exclude=True)
    qwen_input_cny_per_million: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    qwen_output_cny_per_million: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    qwen_model: str = "qwen-plus"
    qwen_base_url: str = Field(default="https://dashscope.aliyuncs.com/compatible-mode/v1", repr=False, exclude=True)
    llm_timeout: float = 45.0

    # ---------- 企业微信 ----------
    wecom_webhook_url: str = Field(default="", repr=False, exclude=True)
    wecom_timeout: float = 10.0

    # ---------- 数据初始化 ----------
    auto_seed: bool = True
    seed_stores: int = 240
    seed_days: int = 84
    seed_random_seed: int = 42

    # ---------- 定时任务（APScheduler）----------
    # 默认关闭，避免测试/临时进程常驻定时线程；.env 中置 true 开启每日自动诊断 + 复盘
    scheduler_enabled: bool = False
    scheduler_hour: int = 7
    scheduler_minute: int = 30
    scheduler_timezone: str = "Asia/Shanghai"
    # 定时复盘是否调用大模型生成「智能解读」（关闭时只用确定性规则模板）
    scheduler_use_llm: bool = False

    @property
    def mysql_configured(self) -> bool:
        return bool(self.mysql_user and self.mysql_password)

    @property
    def resolved_database_url(self) -> str:
        """解析最终数据库连接串。"""
        if self.database_url:
            return self.database_url
        backend = self.db_backend.lower()
        if backend == "mysql" or (backend == "auto" and self.mysql_configured):
            pwd = quote(self.mysql_password, safe="")
            user = quote(self.mysql_user, safe="")
            return (
                f"mysql+pymysql://{user}:{pwd}@{self.mysql_host}:{self.mysql_port}"
                f"/{self.mysql_db}?charset=utf8mb4"
            )
        path = Path(self.sqlite_path) if self.sqlite_path else BASE_DIR / "data" / "store_ops.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path.as_posix()}"

    @property
    def data_backend(self) -> str:
        return "mysql" if self.resolved_database_url.startswith("mysql") else "sqlite"


@lru_cache
def get_settings() -> Settings:
    if os.environ.get("STOREOPS_SKIP_DOTENV") == "1":
        return Settings(_env_file=None)
    return Settings()


settings = get_settings()
