"""排班与备货测试：预测结构、三班次拆分、备货风险、节假日系数、推送留痕。"""
from __future__ import annotations

from datetime import date, timedelta

from app.defaults import INGREDIENTS
from app.services.scheduling import generate_advice, get_advice, push_advice


def test_generate_advice_structure(db, any_store):
    adv = generate_advice(db, any_store["id"], persist=True, use_llm=False)
    assert adv["store_id"] == any_store["id"]
    assert adv["forecast_revenue"] > 0
    assert adv["forecast_orders"] > 0
    assert adv["forecast_traffic"] >= adv["forecast_orders"]

    # 分时：10:00–21:00 共 12 个时段，订单与人手均为非负
    assert len(adv["hourly"]) == 12
    assert [h["hour"] for h in adv["hourly"]] == list(range(10, 22))
    assert all(h["orders"] >= 0 and h["need"] >= 0 for h in adv["hourly"])

    # 三班次：早班 / 晚班 / 高峰支援；缺口 = 建议 - 当前
    assert [s["name"] for s in adv["shifts"]] == ["早班", "晚班", "高峰支援"]
    for s in adv["shifts"]:
        assert s["suggested"] >= 0 and s["current"] >= 0
        assert s["gap"] == s["suggested"] - s["current"]

    # 备货：覆盖全部食材/包材，风险等级合法
    names = {p["ingredient"] for p in adv["purchase"]}
    assert names == {item["ingredient"] for item in INGREDIENTS}
    for p in adv["purchase"]:
        assert p["risk_level"] in ("高", "中", "低", "正常")
        if p["stock_days"] < 0.8:
            assert p["suggested_purchase"] > 0

    assert isinstance(adv["summary"], str) and adv["summary"]
    assert adv["model_mode"] == "rule"

    # 已落库，可回读
    loaded = get_advice(db, adv["id"])
    assert loaded is not None and loaded["id"] == adv["id"]


def test_advice_regenerated_for_same_store_and_date(db, any_store, latest_date):
    """同店同日重新生成会覆盖旧建议（只保留最新一条）。"""
    from sqlalchemy import func, select

    from app.models import ScheduleAdvice

    target = latest_date + timedelta(days=1)
    first = generate_advice(db, any_store["id"], target_date=target, persist=True, use_llm=False)
    second = generate_advice(db, any_store["id"], target_date=target, persist=True, use_llm=False)
    assert first["biz_date"] == second["biz_date"] == target.isoformat()
    count = db.scalar(
        select(func.count()).select_from(ScheduleAdvice).where(
            ScheduleAdvice.store_id == any_store["id"], ScheduleAdvice.biz_date == target
        )
    )
    assert count == 1


def test_holiday_factor_applies(db, any_store, latest_date):
    holiday = date(2027, 1, 1)  # 元旦
    assert (holiday - latest_date).days <= 21
    adv = generate_advice(db, any_store["id"], target_date=holiday, persist=False, use_llm=False)
    assert adv["holiday_name"] == "元旦"
    assert adv["holiday_factor"] > 1.0


def test_push_advice_simulated_and_logged(db, any_store, latest_date):
    adv = generate_advice(db, any_store["id"], target_date=latest_date + timedelta(days=1), persist=True, use_llm=False)
    result = push_advice(db, adv["id"])
    assert result["message"]["status"] in ("已模拟", "已推送")
    assert "排班" in result["message"]["content"] or "班次" in result["message"]["content"]
    loaded = get_advice(db, adv["id"])
    assert loaded["pushed"] is False and loaded["pushed_at"] is None


class _FakeGateway:
    """测试用模型网关：原样返回给定文本，不发网络请求。"""

    active_provider = "qwen"

    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    def generate_text(self, task, system, user, context=""):
        from app.services.llm import LLMResult

        self.calls += 1
        assert task == "schedule_summary"
        return LLMResult(text=self.text, provider="qwen")


def test_llm_summary_prose_is_used(db, any_store):
    gw = _FakeGateway("**结论**：明天客流平稳。\n\n- 排班：高峰支援增加 1 人\n- 备货：优先消化鲜牛肉")
    adv = generate_advice(db, any_store["id"], persist=False, use_llm=True, gateway=gw)
    assert gw.calls == 1
    assert adv["model_mode"] == "qwen"
    assert "明天客流平稳" in adv["summary"]


def test_llm_summary_json_output_rejected(db, any_store):
    """模型若复述 JSON / 代码块，则判为无效并回退到规则模板说明。"""
    template = generate_advice(db, any_store["id"], persist=False, use_llm=False)["summary"]
    bad = _FakeGateway('```json\n{\n  "store": "示例店",\n  "排班说明": ["早班 2 人"]\n}\n```')
    adv = generate_advice(db, any_store["id"], persist=False, use_llm=True, gateway=bad)
    assert bad.calls == 1
    assert adv["model_mode"] == "rule"
    assert adv["summary"] == template
    assert "```" not in adv["summary"]
