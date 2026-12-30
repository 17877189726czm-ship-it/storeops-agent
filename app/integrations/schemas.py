from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, NonNegativeFloat, model_validator, field_validator

from ..defaults import INGREDIENTS

CATALOG = {i["ingredient"]: i for i in INGREDIENTS}


class SyncRequest(BaseModel):
    """只在补同步时接受日期和筛选范围，避免拼错参数后意外扩大拉取范围。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: Literal["pos", "inventory", "all"] = "all"
    sync_type: Literal["full", "incremental", "manual"] = "incremental"
    start_date: date | None = Field(None, description="补同步开始营业日 YYYY-MM-DD，含当天")
    end_date: date | None = Field(None, description="补同步结束营业日，最多连续 366 天，不晚于今天")
    region: str = Field("", max_length=20)
    store_id: str = Field("", max_length=16)

    @field_validator("region", "store_id", mode="before")
    @classmethod
    def reject_whitespace(cls, value):
        if isinstance(value, str) and value and not value.strip():
            raise ValueError("筛选值不能只包含空格")
        return value

    @model_validator(mode="after")
    def check(self):
        if self.sync_type == "manual":
            if not self.start_date or not self.end_date or not 0 <= (self.end_date-self.start_date).days <= 365 or self.end_date > date.today():
                raise ValueError("补同步须指定有效日期范围，最多 366 天且不可晚于今天")
        elif self.start_date or self.end_date or self.region or self.store_id:
            raise ValueError("指定范围请使用 manual")
        return self


class Shop(BaseModel):
    id: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=80)
    region: str = Field(max_length=20)
    city: str = Field(max_length=20)
    store_format: str = Field(max_length=20)
    seats: NonNegativeInt
    table_count: int = Field(gt=0)
    staff_quota: NonNegativeInt
    opened_year: int
    manager_name: str = Field(max_length=30)
    status: str = Field(max_length=10)


class Batch(BaseModel):
    store_id: str
    biz_date: date
    updated_at: datetime


class Hour(BaseModel):
    hour: int = Field(ge=0, le=23)
    orders: NonNegativeInt
    traffic: NonNegativeInt
    cents: NonNegativeInt


class Sales(Batch):
    gross: NonNegativeInt
    discount: NonNegativeInt
    refund: NonNegativeInt
    staff: NonNegativeInt
    hours: list[Hour]
    order_cents: list[NonNegativeInt]

    @model_validator(mode="after")
    def reconcile(self):
        if any(h.cents and not h.orders for h in self.hours):
            raise ValueError("分时有实收金额但没有订单")
        if len({h.hour for h in self.hours}) != len(self.hours) or sum(h.orders for h in self.hours) != len(self.order_cents):
            raise ValueError("订单数量或小时重复")
        if self.gross-self.discount-self.refund != sum(self.order_cents) or sum(h.cents for h in self.hours) != sum(self.order_cents):
            raise ValueError("实收、分时金额和订单金额不平")
        return self


class Item(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    ingredient: str
    unit: str
    opening: NonNegativeFloat
    stock: NonNegativeFloat
    inbound: NonNegativeFloat
    outbound: NonNegativeFloat
    waste: NonNegativeFloat
    daily: NonNegativeFloat
    cost: NonNegativeFloat


class Stock(Batch):
    items: list[Item] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_items(self):
        if len({i.ingredient for i in self.items}) != len(self.items):
            raise ValueError("重复食材")
        for item in self.items:
            if abs(item.opening+item.inbound-item.outbound-item.waste-item.stock) > .0001:
                raise ValueError("期初、出入库、报损与结存不平")
            if CATALOG.get(item.ingredient, {}).get("unit") != item.unit:
                raise ValueError("未知食材或库存单位不匹配")
        return self
