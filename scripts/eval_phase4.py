"""离线评测。临时库只在本进程中使用，不读取开发库或调用外部模型。"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RETRIEVAL = [
    ("客单价怎么算", "核心经营指标"), ("报损率计算口径", "核心经营指标"),
    ("同星期基线如何选择", "同星期基线"), ("环比基线口径", "同星期基线"),
    ("量价齐跌怎么处置", "异常诊断规则"), ("异常诊断分级", "异常诊断规则"),
    ("打烊巡店检查", "日常巡店"), ("开档巡店标准", "日常巡店"),
    ("打折报批", "营销活动审批"), ("会员优惠券审批", "营销活动审批"),
    ("高峰如何加派人手", "门店排班"), ("早班晚班工时", "门店排班"),
    ("生菜安全库存", "食材备货"), ("鲜牛肉叫货", "食材备货"),
    ("日报复盘方法", "经营复盘方法"), ("周报量价拆解", "经营复盘方法"),
    ("店长访问范围", "角色数据权限"), ("区域运营的数据权限", "角色数据权限"),
]
EVIDENCE = {
    "客单价怎么算": "营业额 ÷ 订单量", "报损率计算口径": "报损金额 ÷ 营业额",
    "打烊巡店检查": "临期食材", "开档巡店标准": "员工到岗",
    "打折报批": "区域运营审批", "早班晚班工时": "早班 10:00",
}
TASKS = [
    ("昨天华东营业额", ["query"]), ("昨天营业额最高的5家门店", ["rank"]),
    ("近7天客流趋势", ["trend"]), ("上周和上上周营业额对比", ["compare"]),
    ("S0001昨天营业额下降原因", ["diagnosis"]), ("S0001明天排班", ["schedule"]),
    ("查询S0007库存", ["inventory"]), ("巡店标准是什么", ["knowledge"]),
    ("华东上周经营复盘", ["review"]), ("S0001库存和明天备货建议", ["inventory","schedule"]),
    ("昨天营业额最低的店是哪家，为什么", ["rank","diagnosis"]),
    ("昨天营业额最低的店是哪家，为什么，给出明天排班建议并生成复盘", ["rank","diagnosis","schedule","review"]),
]


def evaluate(db):
    from app.schemas import AskRequest
    from app.services.evaluation import evaluate_dataset, load_golden_set
    from app.services.knowledge import search_docs
    from app.services.metrics import get_latest_date
    from app.services.workflows import run

    report = evaluate_dataset(load_golden_set(), get_latest_date(db))
    report.pop("items")
    retrieval, tasks = [], []
    for q, expected in RETRIEVAL:
        docs = search_docs(db, q)
        position = next((i for i, d in enumerate(docs, 1) if expected in d["title"]), 0)
        evidence = EVIDENCE.get(q)
        retrieval.append(dict(query=q, expected=expected, position=position,
                              evidence=evidence, evidence_hit=(bool(docs) and position==1 and evidence in docs[0]["snippet"]) if evidence else None,
                              top_chunk=docs[0]["chunk_id"] if docs else None,
                              matches=[d["title"] for d in docs]))
    for q, expected in TASKS:
        result = run(db, AskRequest(query=q), local_only=True)
        done = [s["step"] for s in result["steps"] if s["provider"] == "local" and s["status"]=="success"
                and s["step"] != "retrieval"]
        tasks.append(dict(query=q, expected=expected, actual=done, status=result["status"],
                          passed=done == expected and result["hit"]))
    fields = report["field_accuracy"]
    params = [v for k,v in fields.items() if k != "intent"]
    summary = dict(intent_pct=fields["intent"]["accuracy"],
                   parameter_field_pct=round(100*sum(v["passed"] for v in params)/sum(v["total"] for v in params),2),
                   exact_match_pct=report["accuracy"],
                   evidence_pct=round(100*sum(r["evidence_hit"] is True for r in retrieval)/len(EVIDENCE),2),
                   retrieval_top1_pct=round(100*sum(r["position"]==1 for r in retrieval)/len(retrieval),2),
                   retrieval_top3_pct=round(100*sum(bool(r["position"]) for r in retrieval)/len(retrieval),2),
                   task_completion_pct=round(100*sum(t["passed"] for t in tasks)/len(tasks),2))
    return dict(mode="offline", summary=summary, qa=report, retrieval=retrieval, workflows=tasks)


def main():
    with tempfile.TemporaryDirectory() as folder:
        os.environ.update(DATABASE_URL="sqlite:///"+(Path(folder)/"eval.db").as_posix(),
                          REDIS_URL="", DIFY_API_KEY="", DASHSCOPE_API_KEY="", WORKFLOW_CLOUD_ENABLED="false",
                          SYNC_ENABLED="false", SCHEDULER_ENABLED="false", WECOM_WEBHOOK_URL="")
        from app.database import init_db, SessionLocal, engine
        from app.seed import seed_database
        from app.services.diagnosis import ensure_diagnosis_backfill
        try:
            init_db()
            with SessionLocal() as db:
                seed_database(db, num_stores=24, days=42, seed=42)
                ensure_diagnosis_backfill(db, days=7)
                report = evaluate(db)
        finally:
            engine.dispose()
    out = ROOT/"eval"/"reports"/"phase4_local.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report["summary"])
    print(out)


if __name__ == "__main__":
    main()
