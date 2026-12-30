"""分时、订单和库存明细按上游稳定复合键存储。"""
from datetime import datetime
from sqlalchemy import Column, Date, DateTime, Float, Integer, String, Text
from .database import Base


class Task(Base):
    __tablename__ = "sync_tasks"
    id = Column(Integer, primary_key=True)
    source = Column(String(16))
    sync_type = Column(String(16))
    start_date = Column(Date)
    end_date = Column(Date)
    region = Column(String(20))
    store_id = Column(String(16))
    status = Column(String(16), default="running")
    total_count = Column(Integer, default=0)
    inserted_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    started_at = Column(DateTime, default=datetime.now)
    finished_at = Column(DateTime)
    error_message = Column(Text, default="")


class SyncPlan(Base):
    __tablename__ = "sync_plans"
    source = Column(String(16), primary_key=True)
    minutes = Column(Integer, nullable=False)
    active = Column(Integer, nullable=False)


class Checkpoint(Base):
    __tablename__ = "sync_checkpoints"
    source = Column(String(16), primary_key=True)
    stamp = Column(DateTime, nullable=False)


class SyncError(Base):
    __tablename__ = "sync_errors"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, index=True)
    message = Column(Text)


class Version(Base):
    __tablename__ = "sync_versions"
    source = Column(String(16), primary_key=True)
    biz_date = Column(Date, primary_key=True)
    store_id = Column(String(16), primary_key=True)
    stamp = Column(DateTime, nullable=False)


class Hourly(Base):
    __tablename__ = "hourly_metrics"
    biz_date = Column(Date, primary_key=True)
    store_id = Column(String(16), primary_key=True)
    hour = Column(Integer, primary_key=True)
    orders = Column(Integer)
    traffic = Column(Integer)
    cents = Column(Integer)


class Order(Base):
    __tablename__ = "pos_orders"
    biz_date = Column(Date, primary_key=True)
    store_id = Column(String(16), primary_key=True)
    sequence = Column(Integer, primary_key=True)
    cents = Column(Integer)


class Movement(Base):
    __tablename__ = "inventory_movements"
    biz_date = Column(Date, primary_key=True)
    store_id = Column(String(16), primary_key=True)
    ingredient = Column(String(30), primary_key=True)
    opening = Column(Float)
    closing = Column(Float)
    inbound = Column(Float)
    outbound = Column(Float)
    waste = Column(Float)
    cost = Column(Float)
