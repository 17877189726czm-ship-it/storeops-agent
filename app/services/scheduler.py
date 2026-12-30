"""定时任务：APScheduler 每日自动诊断最新营业日 + 生成集团日报复盘。

- 调度器默认关闭（``SCHEDULER_ENABLED=false``），在 .env 中开启后随 FastAPI lifespan 启动/停止。
- 同一时间点按顺序执行：先诊断扫描（幂等覆盖），再生成复盘（确保复盘引用的是当日最新诊断）。
- 每次执行（定时 / 手动）都写入 ``scheduler_runs`` 表，供前端「智能体运行指标」查看。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal
from ..models import ReviewReport, SchedulerRun
from .diagnosis import run_diagnosis
from .metrics import get_latest_date
from .review import generate_review

logger = logging.getLogger("store_ops.scheduler")

JOB_DIAGNOSIS = "daily_diagnosis"
JOB_REVIEW = "daily_review"
JOB_LABELS: dict[str, str] = {JOB_DIAGNOSIS: "每日异常诊断", JOB_REVIEW: "每日集团复盘"}
JOB_DESCS: dict[str, str] = {
    JOB_DIAGNOSIS: "扫描最新营业日全部门店，命中异常规则写入诊断记录（同日幂等覆盖）",
    JOB_REVIEW: "生成全国日报复盘并落库；同一营业日已生成则跳过，避免重复报告",
}
JOB_ALIASES: dict[str, str] = {
    "diagnosis": JOB_DIAGNOSIS,
    JOB_DIAGNOSIS: JOB_DIAGNOSIS,
    "review": JOB_REVIEW,
    JOB_REVIEW: JOB_REVIEW,
}


def _get_tz() -> ZoneInfo:
    """解析调度时区，配置非法时回退到 Asia/Shanghai。"""
    try:
        return ZoneInfo(settings.scheduler_timezone or "Asia/Shanghai")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Asia/Shanghai")


def _record_run(
    db: Session,
    *,
    job_name: str,
    trigger: str,
    status: str,
    detail: dict,
    started_at: datetime,
    duration_ms: int,
) -> SchedulerRun:
    run = SchedulerRun(
        job_name=job_name,
        trigger=trigger,
        status=status,
        detail_json=json.dumps(detail, ensure_ascii=False, default=str),
        duration_ms=duration_ms,
        started_at=started_at,
        finished_at=datetime.now(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _run_to_dict(run: SchedulerRun) -> dict:
    try:
        detail = json.loads(run.detail_json or "{}")
    except json.JSONDecodeError:
        detail = {}
    return {
        "id": run.id,
        "job_name": run.job_name,
        "job_label": JOB_LABELS.get(run.job_name, run.job_name),
        "trigger": run.trigger,
        "status": run.status,
        "detail": detail,
        "duration_ms": run.duration_ms,
        "started_at": run.started_at.isoformat(timespec="seconds") if run.started_at else None,
        "finished_at": run.finished_at.isoformat(timespec="seconds") if run.finished_at else None,
    }


def list_runs(db: Session, limit: int = 10) -> list[dict]:
    """最近的任务运行记录（按开始时间倒序）。"""
    runs = list(
        db.scalars(
            select(SchedulerRun).order_by(SchedulerRun.started_at.desc(), SchedulerRun.id.desc()).limit(limit)
        ).all()
    )
    return [_run_to_dict(r) for r in runs]


def run_diagnosis_job(db: Session, *, trigger: str = "manual", biz_date: date | None = None) -> dict:
    """执行一次诊断任务并记录运行结果（异常不抛出，返回 failed 结构）。"""
    started_at = datetime.now()
    t0 = time.perf_counter()
    try:
        result = run_diagnosis(db, biz_date)
        detail = {
            "date": result["date"],
            "scanned": result["scanned"],
            "records": result["records"],
            "flagged_stores": result["flagged_stores"],
            "by_severity": result["by_severity"],
        }
        summary = (
            f"扫描 {result['scanned']} 家门店，命中 {result['flagged_stores']} 家"
            f"（高 {result['by_severity'].get('高', 0)} / 中 {result['by_severity'].get('中', 0)}）"
        )
        duration_ms = int((time.perf_counter() - t0) * 1000)
        run = _record_run(
            db, job_name=JOB_DIAGNOSIS, trigger=trigger, status="success",
            detail=detail, started_at=started_at, duration_ms=duration_ms,
        )
        return {
            "job": JOB_DIAGNOSIS, "label": JOB_LABELS[JOB_DIAGNOSIS], "status": "success",
            "date": result["date"], "summary": summary, "detail": detail,
            "run_id": run.id, "duration_ms": duration_ms,
        }
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        duration_ms = int((time.perf_counter() - t0) * 1000)
        detail = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        run = _record_run(
            db, job_name=JOB_DIAGNOSIS, trigger=trigger, status="failed",
            detail=detail, started_at=started_at, duration_ms=duration_ms,
        )
        logger.exception("每日诊断任务失败")
        return {
            "job": JOB_DIAGNOSIS, "label": JOB_LABELS[JOB_DIAGNOSIS], "status": "failed",
            "date": biz_date.isoformat() if biz_date else None, "summary": detail["error"],
            "detail": detail, "run_id": run.id, "duration_ms": duration_ms,
        }


def run_review_job(
    db: Session,
    *,
    trigger: str = "manual",
    end_date: date | None = None,
    use_llm: bool | None = None,
    reuse_existing: bool | None = None,
) -> dict:
    """生成集团日报复盘并记录运行结果。

    定时任务默认复用当日已有集团日报（幂等，不重复生成）；手动触发默认重新生成。
    """
    started_at = datetime.now()
    t0 = time.perf_counter()
    allow_llm = settings.scheduler_use_llm if use_llm is None else use_llm
    reuse = (trigger != "manual") if reuse_existing is None else reuse_existing
    try:
        end = end_date or get_latest_date(db)
        if reuse:
            existing = db.scalar(
                select(ReviewReport)
                .where(
                    ReviewReport.scope_type == "group",
                    ReviewReport.period_type == "daily",
                    ReviewReport.start_date == end,
                    ReviewReport.end_date == end,
                )
                .order_by(ReviewReport.id.desc())
                .limit(1)
            )
            if existing is not None:
                detail = {
                    "report_id": existing.id, "title": existing.title,
                    "model_mode": existing.model_mode, "created": False,
                }
                summary = f"{end.isoformat()} 集团日报已存在（#{existing.id}），跳过重复生成"
                duration_ms = int((time.perf_counter() - t0) * 1000)
                run = _record_run(
                    db, job_name=JOB_REVIEW, trigger=trigger, status="success",
                    detail=detail, started_at=started_at, duration_ms=duration_ms,
                )
                return {
                    "job": JOB_REVIEW, "label": JOB_LABELS[JOB_REVIEW], "status": "success",
                    "date": end.isoformat(), "summary": summary, "detail": detail,
                    "run_id": run.id, "duration_ms": duration_ms,
                }

        report = generate_review(
            db, scope_type="group", scope_value="", period_type="daily",
            end_date=end_date, use_llm=allow_llm,
        )
        detail = {
            "report_id": report["id"], "title": report["title"],
            "model_mode": report["model_mode"], "created": True,
            "start": report["start_date"], "end": report["end_date"],
        }
        summary = f"已生成《{report['title']}》（#{report['id']} · {report['model_mode']}）"
        duration_ms = int((time.perf_counter() - t0) * 1000)
        run = _record_run(
            db, job_name=JOB_REVIEW, trigger=trigger, status="success",
            detail=detail, started_at=started_at, duration_ms=duration_ms,
        )
        return {
            "job": JOB_REVIEW, "label": JOB_LABELS[JOB_REVIEW], "status": "success",
            "date": end.isoformat(), "summary": summary, "detail": detail,
            "run_id": run.id, "duration_ms": duration_ms,
        }
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        duration_ms = int((time.perf_counter() - t0) * 1000)
        detail = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        run = _record_run(
            db, job_name=JOB_REVIEW, trigger=trigger, status="failed",
            detail=detail, started_at=started_at, duration_ms=duration_ms,
        )
        logger.exception("每日复盘任务失败")
        return {
            "job": JOB_REVIEW, "label": JOB_LABELS[JOB_REVIEW], "status": "failed",
            "date": end_date.isoformat() if end_date else None, "summary": detail["error"],
            "detail": detail, "run_id": run.id, "duration_ms": duration_ms,
        }


def run_all_jobs(
    db: Session,
    *,
    trigger: str = "manual",
    jobs: list[str] | None = None,
    biz_date: date | None = None,
    use_llm: bool | None = None,
    reuse_review: bool | None = None,
) -> dict:
    """按顺序执行指定任务（默认诊断 → 复盘），复盘日期与诊断日期对齐。"""
    started_at = datetime.now()
    t0 = time.perf_counter()
    selected: list[str] = []
    for raw in (jobs or [JOB_DIAGNOSIS, JOB_REVIEW]):
        name = JOB_ALIASES.get(str(raw).strip())
        if name and name not in selected:
            selected.append(name)
    if not selected:
        selected = [JOB_DIAGNOSIS, JOB_REVIEW]

    results: list[dict] = []
    for name in selected:
        if name == JOB_DIAGNOSIS:
            results.append(run_diagnosis_job(db, trigger=trigger, biz_date=biz_date))
        elif name == JOB_REVIEW:
            results.append(
                run_review_job(db, trigger=trigger, end_date=biz_date, use_llm=use_llm, reuse_existing=reuse_review)
            )
    ok = sum(1 for r in results if r["status"] == "success")
    return {
        "trigger": trigger,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "duration_ms": int((time.perf_counter() - t0) * 1000),
        "success": ok,
        "failed": len(results) - ok,
        "jobs": results,
    }


def sync_tick():
    from .sync import SyncRequest, run_sync
    now = datetime.now()
    minute = now.hour * 60 + now.minute
    from .sync_plan import plans
    with SessionLocal() as db:
        plan = plans(db)
    active = [key for key, cfg in plan.items() if cfg["active"]]
    if minute == 30 and active:
        yesterday = now.date() - timedelta(days=1)
        run_sync(SyncRequest(source="all" if len(active)==2 else active[0],sync_type="manual",start_date=yesterday,end_date=yesterday))
    pos = "pos" in active and minute % plan["pos"]["minutes"] == 0
    inv = "inventory" in active and minute % plan["inventory"]["minutes"] == 0
    if pos or inv:
        run_sync(SyncRequest(source="all" if pos and inv else "pos" if pos else "inventory"))
    if minute % settings.diagnosis_minutes == 0:
        with SessionLocal() as db:
            if get_latest_date(db) == now.date():
                run_diagnosis(db,now.date())


class SchedulerService:
    """APScheduler 生命周期管理：随应用启动 / 停止，并提供状态查询。"""

    JOB_ID = "daily_jobs"

    def __init__(self) -> None:
        self._scheduler: BackgroundScheduler | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._scheduler and self._scheduler.running)

    def start(self) -> bool:
        """启动调度器（未启用时直接返回 False）。重复调用幂等。"""
        if not settings.scheduler_enabled:
            return False
        with self._lock:
            if self.running:
                return True
            tz = _get_tz()
            sch = BackgroundScheduler(timezone=tz)
            trigger = CronTrigger(hour=settings.scheduler_hour, minute=settings.scheduler_minute, timezone=tz)
            sch.add_job(
                self._scheduled_run,
                trigger=trigger,
                id=self.JOB_ID,
                name="每日诊断与集团复盘",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
            if settings.sync_enabled:
                sch.add_job(sync_tick, CronTrigger(second=0,timezone=tz), id="sync_tick",
                            coalesce=True,max_instances=1,misfire_grace_time=45)
            sch.start()
            self._scheduler = sch
            logger.info(
                "定时任务已启动：每日 %02d:%02d (%s)，诊断 → 复盘",
                settings.scheduler_hour, settings.scheduler_minute, settings.scheduler_timezone,
            )
            return True

    def shutdown(self) -> None:
        with self._lock:
            if self._scheduler is not None:
                try:
                    self._scheduler.shutdown(wait=False)
                except Exception:  # noqa: BLE001
                    logger.exception("定时任务停止异常")
                self._scheduler = None

    def _scheduled_run(self) -> None:
        """调度线程内执行：独立数据库会话，异常记录到 scheduler_runs。"""
        with SessionLocal() as db:
            try:
                day = date.today()-timedelta(days=1) if settings.sync_enabled else None
                result = run_all_jobs(db, trigger="scheduled",biz_date=day)
                logger.info(
                    "定时任务执行完成：成功 %s 项 / 失败 %s 项，耗时 %s ms",
                    result["success"], result["failed"], result["duration_ms"],
                )
            except Exception:  # noqa: BLE001
                logger.exception("定时任务执行异常")

    def next_run_at(self) -> str | None:
        if not self.running or self._scheduler is None:
            return None
        job = self._scheduler.get_job(self.JOB_ID)
        if job is None or job.next_run_time is None:
            return None
        return job.next_run_time.isoformat(timespec="seconds")

    def status(self, db: Session) -> dict:
        """调度器配置、下次执行时间与最近运行记录。"""
        hh, mm = settings.scheduler_hour, settings.scheduler_minute
        return {
            "enabled": settings.scheduler_enabled,
            "running": self.running,
            "schedule": {
                "hour": hh, "minute": mm, "timezone": settings.scheduler_timezone,
                "cron_text": f"每日 {hh:02d}:{mm:02d}",
                "use_llm": settings.scheduler_use_llm,
            },
            "next_run_at": self.next_run_at(),
            "jobs": [
                {"id": JOB_DIAGNOSIS, "label": JOB_LABELS[JOB_DIAGNOSIS], "desc": JOB_DESCS[JOB_DIAGNOSIS]},
                {"id": JOB_REVIEW, "label": JOB_LABELS[JOB_REVIEW], "desc": JOB_DESCS[JOB_REVIEW]},
            ],
            "runs": list_runs(db, limit=8),
        }


scheduler_service = SchedulerService()
