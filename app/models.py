"""ORM 数据模型：门店经营、诊断、排班、复盘、知识库、问数日志。"""
from __future__ import annotations

from datetime import date, datetime
from sqlalchemy.dialects.mysql import MEDIUMTEXT

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Double,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class Store(Base):
    """门店档案。"""

    __tablename__ = "stores"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    region: Mapped[str] = mapped_column(String(20), index=True)
    city: Mapped[str] = mapped_column(String(20), index=True)
    store_format: Mapped[str] = mapped_column(String(20))
    seats: Mapped[int] = mapped_column(Integer)
    table_count: Mapped[int] = mapped_column(Integer)
    staff_quota: Mapped[int] = mapped_column(Integer)
    opened_year: Mapped[int] = mapped_column(Integer)
    manager_name: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(10), default="营业中")


class DailyMetric(Base):
    """门店每日经营指标（来自 POS 与库存系统，已按统一口径落库）。"""

    __tablename__ = "daily_metrics"
    __table_args__ = (
        UniqueConstraint("store_id", "biz_date", name="uq_metric_store_date"),
        Index("ix_metric_date_store", "biz_date", "store_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(String(16), ForeignKey("stores.id"), index=True)
    biz_date: Mapped[date] = mapped_column(Date, index=True)
    revenue: Mapped[float] = mapped_column(Float().with_variant(Double(), "mysql"))
    orders: Mapped[int] = mapped_column(Integer)
    traffic: Mapped[int] = mapped_column(Integer)
    waste_cost: Mapped[float] = mapped_column(Float().with_variant(Double(), "mysql"), default=0.0)
    on_duty_staff: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="POS/库存")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class InventoryItem(Base):
    """门店食材/包材库存快照。"""

    __tablename__ = "inventory_items"
    __table_args__ = (UniqueConstraint("store_id", "ingredient", name="uq_inventory_store_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(String(16), ForeignKey("stores.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(30))
    category: Mapped[str] = mapped_column(String(10))
    unit: Mapped[str] = mapped_column(String(10))
    stock_qty: Mapped[float] = mapped_column(Float)
    avg_daily_usage: Mapped[float] = mapped_column(Float)
    usage_per_order: Mapped[float] = mapped_column(Float)
    shelf_life_days: Mapped[int] = mapped_column(Integer)
    target_coverage_days: Mapped[float] = mapped_column(Float, default=1.5)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    updated_date: Mapped[date] = mapped_column(Date)


class DiagnosisRule(Base):
    """诊断规则：阈值可配置，支持运营反馈后迭代。"""

    __tablename__ = "diagnosis_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(40))
    cause_category: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text, default="")
    condition_json: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(4), default="中")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class DiagnosisRecord(Base):
    """单店单日异常诊断结果。"""

    __tablename__ = "diagnosis_records"
    __table_args__ = (Index("ix_diag_date_store", "biz_date", "store_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(24), index=True)
    store_id: Mapped[str] = mapped_column(String(16), ForeignKey("stores.id"), index=True)
    biz_date: Mapped[date] = mapped_column(Date, index=True)
    rule_code: Mapped[str] = mapped_column(String(40))
    rule_name: Mapped[str] = mapped_column(String(40))
    cause_category: Mapped[str] = mapped_column(String(30), index=True)
    severity: Mapped[str] = mapped_column(String(4))
    main_cause: Mapped[str] = mapped_column(String(200))
    evidence_json: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="待处理")
    adopted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class StoreFollowup(Base):
    """保留执行时的事实，诊断重扫或库存覆盖后仍可复查。"""

    __tablename__ = "store_followups"
    __table_args__ = (
        UniqueConstraint("store_id", "day", "kind", "subject", name="uq_store_followup_issue"),
        Index("ix_store_followup_time", "store_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), ForeignKey("stores.id"))
    day: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(96))
    action: Mapped[str] = mapped_column(String(300))
    actor: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    stock_days: Mapped[float | None] = mapped_column(Float, nullable=True)


class DiagnosisArchive(Base):
    """重扫后已不再命中的已处理诊断，独立保存，不参与当前异常统计。"""

    __tablename__ = "diagnosis_archive"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), index=True)
    biz_date: Mapped[date] = mapped_column(Date, index=True)
    rule_code: Mapped[str] = mapped_column(String(40))
    adopted: Mapped[bool] = mapped_column(Boolean)
    snapshot: Mapped[str] = mapped_column(Text)
    archived_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ScheduleAdvice(Base):
    """排班与备货建议。"""

    __tablename__ = "schedule_advices"
    __table_args__ = (Index("ix_schedule_store_date", "store_id", "biz_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(String(16), ForeignKey("stores.id"), index=True)
    biz_date: Mapped[date] = mapped_column(Date)
    forecast_traffic: Mapped[int] = mapped_column(Integer)
    forecast_orders: Mapped[int] = mapped_column(Integer)
    forecast_revenue: Mapped[float] = mapped_column(Float)
    holiday_factor: Mapped[float] = mapped_column(Float, default=1.0)
    trend_factor: Mapped[float] = mapped_column(Float, default=1.0)
    hourly_json: Mapped[str] = mapped_column(Text)
    shifts_json: Mapped[str] = mapped_column(Text)
    purchase_json: Mapped[str] = mapped_column(Text)
    risks_json: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text)
    model_mode: Mapped[str] = mapped_column(String(20), default="rule")
    pushed: Mapped[bool] = mapped_column(Boolean, default=False)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class StoreNotice(Base):
    """独立的店长通知队列，同一条建议在每种模式下只创建一次。"""
    __tablename__ = "store_notices"
    __table_args__ = (UniqueConstraint("log_id", "mode"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    log_id: Mapped[int] = mapped_column(ForeignKey("qa_logs.id"))
    account_id: Mapped[str] = mapped_column(String(32), index=True)
    store_id: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(12))
    destination: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str] = mapped_column(String(100), default="")
    due: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class WecomMessage(Base):
    """企业微信推送记录（真实发送或模拟留痕）。"""

    __tablename__ = "wecom_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    biz_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    msg_type: Mapped[str] = mapped_column(String(20), default="schedule")
    title: Mapped[str] = mapped_column(String(120))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="已模拟")
    target: Mapped[str] = mapped_column(String(80), default="模拟-店长群")
    response_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ReviewReport(Base):
    """经营复盘报告。"""

    __tablename__ = "review_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(10))  # group | region | store
    scope_value: Mapped[str] = mapped_column(String(40), default="")
    period_type: Mapped[str] = mapped_column(String(10))  # daily | weekly
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    title: Mapped[str] = mapped_column(String(160))
    content_md: Mapped[str] = mapped_column(Text)
    stats_json: Mapped[str] = mapped_column(Text)
    model_mode: Mapped[str] = mapped_column(String(20), default="rule")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class KnowledgeDoc(Base):
    """可检索的经营管理知识：指标口径、巡店标准、营销规范等。"""

    __tablename__ = "knowledge_docs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_type: Mapped[str] = mapped_column(String(20), index=True)
    title: Mapped[str] = mapped_column(String(120))
    tags: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(60), default="集团运营中心")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class KnowledgeVersion(Base):
    """文档快照。原有 knowledge_docs 不需要改表。"""
    __tablename__ = "knowledge_versions"
    doc_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(12))
    scope_value: Mapped[str] = mapped_column(String(80))
    audience: Mapped[str] = mapped_column(String(16))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    published_at: Mapped[datetime] = mapped_column(DateTime)
    author: Mapped[str] = mapped_column(String(120))
    restored_from: Mapped[int | None] = mapped_column(Integer)
    snapshot: Mapped[str] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"))


class KnowledgeTrash(Base):
    """保留原文和文档 ID，移入回收站后停止检索。"""
    __tablename__ = "knowledge_trash"
    doc_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class QaLog(Base):
    """问数日志：用于统计问数命中率、收集反馈持续优化。"""

    __tablename__ = "qa_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(48), index=True)
    role: Mapped[str] = mapped_column(String(16), default="ops")
    query: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(30), default="unknown")
    parsed_json: Mapped[str] = mapped_column(Text, default="{}")
    answer: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(20), default="rule")
    narrative_mode: Mapped[str] = mapped_column(String(20), default="rule")
    hit: Mapped[bool] = mapped_column(Boolean, default=False)
    feedback: Mapped[str | None] = mapped_column(String(8), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class AdviceDecision(Base):
    """店长对一条 Chatflow 建议的处置历史，不修改诊断记录或业务系统。"""

    __tablename__ = "chatflow_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    log_id: Mapped[int] = mapped_column(ForeignKey("qa_logs.id"), index=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    store_id: Mapped[str] = mapped_column(String(16))
    decision: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class SchedulerRun(Base):
    """定时任务运行记录：每日诊断 / 集团日报复盘（含手动触发）。"""

    __tablename__ = "scheduler_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(String(40), index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | manual | startup
    status: Mapped[str] = mapped_column(String(16), default="success")  # success | failed
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WorkflowRun(Base):
    """节点耗时与云端追踪信息，问题与反馈关联原有问数日志。"""
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    log_id: Mapped[int] = mapped_column(ForeignKey("qa_logs.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    steps_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Account(Base):
    __tablename__ = "auth_accounts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    username: Mapped[str] = mapped_column(String(48), unique=True)
    password_hash: Mapped[str] = mapped_column(String(160))
    role: Mapped[str] = mapped_column(String(12))
    scope_value: Mapped[str] = mapped_column(String(40))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class LoginSession(Base):
    __tablename__ = "auth_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("auth_accounts.id"), index=True)
    expires_at: Mapped[int] = mapped_column(Integer, index=True)
