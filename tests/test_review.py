"""经营复盘测试：集团/区域/门店范围、日报/周报、报告结构与沉淀。"""
from __future__ import annotations

from datetime import timedelta

from app.services.review import generate_review, get_report, list_reports


def test_generate_group_daily_review(db, latest_date):
    report = generate_review(db, scope_type="group", scope_value="", period_type="daily", end_date=latest_date, use_llm=False)
    assert report["id"] is not None
    assert report["scope_type"] == "group"
    assert report["start_date"] == report["end_date"] == latest_date.isoformat()
    assert report["stats"]["store_count"] == 24
    assert report["stats"]["target"]["revenue"] > 0
    assert report["model_mode"] == "rule"

    md = report["content_md"]
    for heading in ("经营概览", "异常诊断摘要", "排班与备货执行", "行动建议", "指标口径"):
        assert heading in md
    assert "全国" in report["title"] or "集团" in report["title"]

    # 沉淀后可查询
    loaded = get_report(db, report["id"])
    assert loaded is not None and loaded["title"] == report["title"]


def test_generate_weekly_review(db, latest_date):
    report = generate_review(db, scope_type="group", scope_value="", period_type="weekly", end_date=latest_date, use_llm=False)
    assert report["start_date"] == (latest_date - timedelta(days=6)).isoformat()
    assert report["end_date"] == latest_date.isoformat()
    assert "周报" in report["title"]


def test_generate_region_and_store_review(db, latest_date, any_store):
    region_report = generate_review(db, scope_type="region", scope_value=any_store["region"], period_type="daily", end_date=latest_date, use_llm=False)
    assert region_report["stats"]["store_count"] >= 1
    assert region_report["stats"]["store_count"] <= 24
    assert any_store["region"] in region_report["title"]

    store_report = generate_review(db, scope_type="store", scope_value=any_store["id"], period_type="daily", end_date=latest_date, use_llm=False)
    assert store_report["stats"]["store_count"] == 1
    assert any_store["name"] in store_report["title"]


def test_list_reports_newest_first(db, latest_date):
    generate_review(db, scope_type="group", scope_value="", period_type="daily", end_date=latest_date, use_llm=False)
    items = list_reports(db, limit=10)
    assert len(items) >= 1
    assert items[0]["id"] >= items[-1]["id"]


class _FakeGateway:
    """测试用模型网关：返回固定解读要点，不发网络请求。"""

    active_provider = "qwen"

    def __init__(self, text: str | None = "- **解读要点**：全国整体平稳，重点关注高风险门店。"):
        self._text = text
        self.calls = 0

    def generate_text(self, task, system, user, context=""):
        from app.services.llm import LLMResult

        self.calls += 1
        return LLMResult(text=self._text, provider="qwen") if self._text is not None else None


def test_review_llm_adds_insight_but_keeps_tables(db, latest_date):
    gw = _FakeGateway("```markdown\n## 标题会被去掉\n- 第一条：整体营业额较同星期基线小幅下降。\n```")
    report = generate_review(
        db, scope_type="group", scope_value="", period_type="daily", end_date=latest_date,
        gateway=gw, use_llm=True,
    )
    assert gw.calls == 1
    assert report["model_mode"] == "qwen"
    md = report["content_md"]
    # 模型只贡献「智能解读」，确定性正文与表格仍完整保留
    assert "## 智能解读" in md and "第一条：整体营业额较同星期基线小幅下降" in md
    assert "标题会被去掉" not in md and "```" not in md
    assert md.index("## 智能解读") < md.index("## 一、经营概览")
    for heading in ("异常诊断摘要", "排班与备货执行", "行动建议", "指标口径"):
        assert heading in md
    assert "| 营业额 |" in md and "| 损耗率 |" in md


def test_review_llm_failure_falls_back_to_rule(db, latest_date):
    gw = _FakeGateway(None)
    report = generate_review(
        db, scope_type="group", scope_value="", period_type="daily", end_date=latest_date,
        gateway=gw, use_llm=True,
    )
    assert report["model_mode"] == "rule"
    assert "## 智能解读" not in report["content_md"]
    assert "## 一、经营概览" in report["content_md"]
