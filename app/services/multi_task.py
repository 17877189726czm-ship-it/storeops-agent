"""华东演示库的只读组合查询。任务顺序和依赖由服务端固定。"""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .tool_executor import Params, execute, get_latest_date

Task = Literal["metric_rank", "diagnose", "schedule", "inventory"]
ORDER = ("metric_rank", "diagnose", "schedule", "inventory")


class MultiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: Literal["华东"]
    store_id: str = Field(pattern=r"^(S[0-9]{4})?$")
    tasks: list[Task] = Field(min_length=2, max_length=4)
    current_date: date
    data_end: date
    history: date | None = None
    target_date: date | None = None

    @model_validator(mode="after")
    def validate_plan(self):
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError("任务重复")
        self.tasks = [task for task in ORDER if task in self.tasks]
        if ("metric_rank" in self.tasks) == bool(self.store_id):
            raise ValueError("按区域排名或指定单店，二者择一")
        if self.data_end > self.current_date:
            raise ValueError("数据截止日不能晚于当前日期")
        if bool(set(self.tasks) & {"metric_rank", "diagnose"}) != bool(self.history):
            raise ValueError("排名和诊断需要一个历史营业日")
        if self.history and (self.history > self.data_end or self.history.toordinal() <= 28):
            raise ValueError("历史日期超出范围")
        if bool(set(self.tasks) & {"schedule", "inventory"}) != bool(self.target_date):
            raise ValueError("排班和备货需要计划日期")
        if self.target_date and (self.target_date < self.current_date or
                                 not 1 <= (self.target_date - self.data_end).days <= 21):
            raise ValueError("计划日期超出预测窗口")
        return self


def run_multi(db, p: MultiRequest, scope):
    if p.data_end != get_latest_date(db):
        raise ValueError("请更新数据截止日")
    store = p.store_id
    steps = {}
    errors = {}
    if "metric_rank" in p.tasks:
        if scope != {"type": "region", "value": p.region}:
            raise PermissionError("区域排名超出范围")
        ranked = execute(db, "metrics/rank", Params(region=p.region, date=p.history,
                         metrics=["revenue"], rank_by="change", sort="asc", limit=1), scope)
        facts = ranked.get("facts") or {}
        if not ranked.get("hit") or not facts.get("top"):
            return {"success": False, "code": "no_decline"}
        if facts.get("unique_first") is not True:
            return {"success": False, "code": "tie"}
        top = facts["top"][0]
        change = top["changes"].get("revenue_chg")
        if change is None or change >= 0:
            return {"success": False, "code": "no_decline"}
        store = top["store_id"]
        steps["metric_rank"] = dict(store=top["store"], revenue=top["values"]["revenue"], change=change)

    def call(tool, **fields):
        return execute(db, tool, Params(region=p.region, store_id=store, **fields), scope)

    if "diagnose" in p.tasks:
        try:
            diag = call("diagnosis", date=p.history)
            f = diag.get("facts") or {}
            if diag.get("hit") and f.get("store_id") == store and f.get("date") == str(p.history):
                steps["diagnose"] = f
            else:
                errors["diagnose"] = "缺少该店当日诊断数据"
        except ValueError:
            errors["diagnose"] = "无法完成该日诊断"
    if p.target_date:
        try:
            advice = call("schedule", target_date=p.target_date)
            if advice["store_id"] != store or advice["biz_date"] != str(p.target_date):
                raise ValueError("计划范围不一致")
        except ValueError:
            for task in ("schedule", "inventory"):
                if task in p.tasks:
                    errors[task] = "目标日预测不可用"
        else:
            if "schedule" in p.tasks:
                steps["schedule"] = {k: advice[k] for k in ("forecast_orders", "max_suggested", "shifts")}
            if "inventory" in p.tasks:
                try:
                    snapshot = call("inventory", date=p.data_end)
                    if not snapshot.get("hit") or not advice["purchase"]:
                        raise ValueError("库存快照不可用")
                    steps["inventory"] = dict(forecast_orders=advice["forecast_orders"],
                                              purchase=advice["purchase"])
                except ValueError:
                    errors["inventory"] = "缺少与截止日一致的库存快照"
    return dict(success=bool(steps), data=dict(plan=p.model_dump(mode="json"), store_id=store,
                                               steps=steps, errors=errors))
