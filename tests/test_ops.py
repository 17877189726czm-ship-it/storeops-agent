"""定时任务（APScheduler 作业函数）与导出（CSV / Markdown）测试。"""
from __future__ import annotations

from sqlalchemy import delete, func, select

from app.models import ReviewReport, SchedulerRun
from app.services import scheduler as sched
from app.services.scheduling import generate_advice
from app.services.review import generate_review


# ---------------------------------------------------------------------------
# 定时任务：任务函数 / 幂等 / 手动触发 API
# ---------------------------------------------------------------------------
def test_scheduler_status_and_manual_run(client, db):
    status = client.get("/api/scheduler/status").json()
    assert status["enabled"] is False and status["running"] is False
    assert status["next_run_at"] is None
    assert [j["id"] for j in status["jobs"]] == ["daily_diagnosis", "daily_review"]
    assert status["schedule"]["cron_text"].startswith("每日 ")

    r = client.post("/api/scheduler/run", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["trigger"] == "manual" and body["success"] == 2 and body["failed"] == 0
    jobs = {j["job"]: j for j in body["jobs"]}
    assert jobs["daily_diagnosis"]["status"] == "success"
    assert "flagged_stores" in jobs["daily_diagnosis"]["detail"]
    assert jobs["daily_review"]["detail"]["created"] is True
    assert "report_id" in jobs["daily_review"]["detail"]

    after = client.get("/api/scheduler/status").json()
    assert len(after["runs"]) == 2
    assert {r["job_name"] for r in after["runs"]} == {"daily_diagnosis", "daily_review"}
    assert all(r["trigger"] == "manual" for r in after["runs"])

    runs_api = client.get("/api/scheduler/runs?limit=5").json()
    assert runs_api["total"] == 2


def test_scheduled_review_is_idempotent_and_manual_regenerates(db, latest_date):
    # 其他用例可能已生成过当日集团日报，先清理保证本用例独立
    db.execute(delete(ReviewReport).where(
        ReviewReport.scope_type == "group", ReviewReport.period_type == "daily",
        ReviewReport.start_date == latest_date, ReviewReport.end_date == latest_date,
    ))
    db.commit()
    first = sched.run_review_job(db, trigger="scheduled", use_llm=False)
    assert first["status"] == "success" and first["detail"]["created"] is True
    second = sched.run_review_job(db, trigger="scheduled", use_llm=False)
    assert second["status"] == "success" and second["detail"]["created"] is False
    assert second["detail"]["report_id"] == first["detail"]["report_id"]
    count = db.scalar(
        select(func.count(ReviewReport.id)).where(
            ReviewReport.scope_type == "group", ReviewReport.period_type == "daily",
            ReviewReport.start_date == latest_date, ReviewReport.end_date == latest_date,
        )
    )
    assert count == 1

    manual = sched.run_review_job(db, trigger="manual", use_llm=False)
    assert manual["status"] == "success" and manual["detail"]["created"] is True
    assert manual["detail"]["report_id"] != first["detail"]["report_id"]


def test_run_all_jobs_partial_selection_and_bad_date(client):
    only_diag = client.post("/api/scheduler/run", json={"jobs": ["diagnosis"]}).json()
    assert [j["job"] for j in only_diag["jobs"]] == ["daily_diagnosis"]

    only_rev = client.post("/api/scheduler/run", json={"jobs": ["review"]}).json()
    assert [j["job"] for j in only_rev["jobs"]] == ["daily_review"]

    bad = client.post("/api/scheduler/run", json={"date": "2026/12/14"})
    assert bad.status_code == 400

    explicit = client.post("/api/scheduler/run", json={"jobs": ["diagnosis"], "date": "2026-12-13"}).json()
    assert explicit["jobs"][0]["date"] == "2026-12-13"


def test_job_failure_is_recorded_not_raised(db, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("模拟诊断失败")

    monkeypatch.setattr(sched, "run_diagnosis", boom)
    res = sched.run_diagnosis_job(db, trigger="manual")
    assert res["status"] == "failed" and "模拟诊断失败" in res["summary"]
    run = db.get(SchedulerRun, res["run_id"])
    assert run is not None and run.status == "failed" and run.trigger == "manual"


def test_scheduler_start_disabled_returns_false():
    assert sched.SchedulerService().start() is False


# ---------------------------------------------------------------------------
# 导出：诊断 CSV / 排班 CSV / 复盘 Markdown / 问数 MD·CSV
# ---------------------------------------------------------------------------
def test_export_diagnosis_csv_follows_filters(client):
    all_csv = client.get("/api/diagnosis/records/export")
    assert all_csv.status_code == 200
    assert all_csv.headers["content-type"].startswith("text/csv")
    assert "attachment" in all_csv.headers["content-disposition"]
    assert "filename*=UTF-8''" in all_csv.headers["content-disposition"]
    assert all_csv.content[:3] == b"\xef\xbb\xbf"  # UTF-8 BOM，Excel 中文不乱码
    text = all_csv.content.decode("utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    records = client.get("/api/diagnosis/records").json()
    assert lines[0].startswith("门店编号,门店名称,区域")
    assert len(lines) == records["total"] + 1
    assert "处置建议" in lines[0]

    high_csv = client.get("/api/diagnosis/records/export", params={"severity": "高"})
    high_text = high_csv.content.decode("utf-8-sig")
    high_lines = [ln for ln in high_text.splitlines() if ln.strip()]
    high_records = client.get("/api/diagnosis/records", params={"severity": "高"}).json()
    assert len(high_lines) == high_records["total"] + 1
    assert ",高," in high_text

    empty_csv = client.get("/api/diagnosis/records/export", params={"date": "2026-12-14", "keyword": "不存在的门店xyz"})
    assert empty_csv.status_code == 200
    assert len([ln for ln in empty_csv.content.decode("utf-8-sig").splitlines() if ln.strip()]) == 1

    bad = client.get("/api/diagnosis/records/export", params={"date": "bad-date"})
    assert bad.status_code == 400


def test_export_schedule_csv(client, db, any_store):
    advice = generate_advice(db, any_store["id"], persist=True, use_llm=False)
    r = client.get(f"/api/schedule/advice/{advice['id']}/export")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    text = r.content.decode("utf-8-sig")
    assert "门店" in text and any_store["name"] in text
    assert "班次,时段,当前人数,建议人数,缺口,说明" in text
    assert "食材/包材,类别,现有库存" in text
    assert "早班" in text
    missing = client.get("/api/schedule/advice/999999/export")
    assert missing.status_code == 404


def test_export_review_markdown(client, db, latest_date):
    report = generate_review(db, scope_type="group", period_type="daily", end_date=latest_date, use_llm=False)
    r = client.get(f"/api/review/reports/{report['id']}/export")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert "attachment" in r.headers["content-disposition"]
    assert r.text.startswith(f"# {report['title']}")
    assert "## 一、经营概览" in r.text
    missing = client.get("/api/review/reports/999999/export")
    assert missing.status_code == 404


def test_export_qa_markdown_and_csv(client):
    columns = [{"key": "store", "label": "门店"}, {"key": "revenue_chg", "label": "营业额变化"}]
    rows = [{"store": "A店", "revenue_chg": "-20.0%"}]
    base = {"query": "昨天哪些店下滑", "answer_md": "**结论**：2 家门店下滑", "columns": columns, "rows": rows}

    md = client.post("/api/qa/export", json={**base, "format": "md"})
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "# 问数结果" in md.text and "> 问题：昨天哪些店下滑" in md.text
    assert "| 门店 | 营业额变化 |" in md.text and "| A店 | -20.0% |" in md.text

    csv_resp = client.post("/api/qa/export", json={**base, "format": "csv"})
    assert csv_resp.status_code == 200
    text = csv_resp.content.decode("utf-8-sig")
    assert text.splitlines()[0] == "门店,营业额变化"
    assert text.splitlines()[1] == "A店,-20.0%"

    # 无表格时 CSV 退化为「问题/回答」两列，Markdown 仍可导出
    plain = {"format": "csv", "query": "损耗率怎么算", "answer_md": "损耗率=报损÷营业额"}
    fallback = client.post("/api/qa/export", json=plain)
    assert fallback.status_code == 200
    assert "损耗率=报损÷营业额" in fallback.content.decode("utf-8-sig")
    md_plain = client.post("/api/qa/export", json={**plain, "format": "md"})
    assert "## 数据明细" not in md_plain.text
