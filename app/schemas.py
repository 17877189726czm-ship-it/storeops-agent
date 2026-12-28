"""API 请求模型（Pydantic v2）。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Scope(BaseModel):
    """角色数据范围：group 全国 / region 区域 / store 门店。"""

    type: Literal["group", "region", "store"] = "group"
    value: str = ""


class AskRequest(BaseModel):
    """问数请求。"""

    query: str = Field(min_length=1, max_length=300)
    session_id: str | None = Field(default=None, max_length=64)
    role: Literal["manager", "ops"] = "ops"
    scope: Scope = Field(default_factory=Scope)


class FeedbackRequest(BaseModel):
    feedback: Literal["up", "down"]


class DiagnosisRunRequest(BaseModel):
    date: str | None = None
    region: str | None = None
    store_id: str | None = None


class AdoptionRequest(BaseModel):
    adopted: bool


class RuleUpdateRequest(BaseModel):
    enabled: bool | None = None
    condition: dict | None = None
    suggestion: str | None = None


class ScheduleRequest(BaseModel):
    store_id: str
    date: str | None = None


class ReviewRequest(BaseModel):
    scope_type: Literal["group", "region", "store"] = "group"
    scope_value: str = ""
    period_type: Literal["daily", "weekly"] = "daily"
    end_date: str | None = None


class SchedulerRunRequest(BaseModel):
    """手动触发定时任务：jobs 为空表示诊断 + 复盘全部执行；date 为业务日期（默认数据截止日）。"""

    jobs: list[Literal["diagnosis", "review"]] | None = None
    date: str | None = None


class QAExportRequest(BaseModel):
    """问数结果导出：由前端把当前回答与表格数据交给服务端生成 MD / CSV 附件。"""

    format: Literal["md", "csv"] = "md"
    query: str = Field(default="", max_length=300)
    answer_md: str = Field(default="", max_length=30000)
    columns: list[dict] = Field(default_factory=list, max_length=40)
    rows: list[dict] = Field(default_factory=list, max_length=200)
