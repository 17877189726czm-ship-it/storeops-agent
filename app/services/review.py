"""经营复盘服务：日报/周报自动生成（集团/区域/门店三种范围），沉淀为可追溯的报告记录。"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..cache import cache
from ..models import DailyMetric, DiagnosisRecord, ReviewReport, ScheduleAdvice, Store
from .llm import LLMGateway, llm_gateway
from .metrics import (
    aggregate_snapshots,
    compute_changes,
    fmt_money_exact,
    fmt_pct,
    fmt_pp,
    get_baseline_same_weekday,
    get_prev_period,
    get_store_scope,
)
from .nlu import CHG_KEY_BY_METRIC

# 主因 -> 行动建议库（区域运营反馈迭代）
ACTION_LIBRARY: dict[str, list[str]] = {
    "客流下滑": [
        "核对商圈客流、竞品促销与周边活动，输出一页商圈简报；",
        "检查点评/抖音/美团曝光与团购核销，恢复异常投放；",
        "高峰前 30 分钟安排迎宾引流岗，3 日内复盘客流是否回到基线 -5% 以内。",
    ],
    "客单价下滑": [
        "复盘近 3 日折扣、满减叠加与套餐销售结构，暂停低效折扣；",
        "检查高毛利单品是否下架/售罄，恢复“主食+小食+饮品”组合推荐；",
        "低于 8.5 折活动须按营销规范补报区域审批。",
    ],
    "量价齐跌": [
        "区域运营当日电话或到店复盘，排查食安投诉、差评与周边突发事件；",
        "启动老客召回 + 套餐升级组合动作，次日跟踪止跌情况；",
        "检查排班与出品效率，必要时启用邻店支援。",
    ],
    "折扣过度": [
        "评估在投折扣 ROI 与毛利变化，限制叠加券；",
        "以套餐升级、加料购替代直接降价，设置活动结束后的客流观察期。",
    ],
    "转化下滑": [
        "回看高峰等位与出餐时长，排查排队流失；",
        "高峰时段增设点单/取餐支援岗，优化取餐动线；",
        "检查收银/POS 与点单设备状态。",
    ],
    "备货过量/损耗": [
        "按效期执行先进先出，复核昨日订货量；",
        "短保食材改为小批量多频次补货，次日缩减订货 10%–15%；",
        "核查报损登记规范性，连续 3 日超标纳入店长月度考核。",
    ],
}

SCOPE_LABEL = {"group": "全国", "region": "", "store": ""}


def _load_scope_stores(db: Session, scope_type: str, scope_value: str) -> tuple[list[Store], str]:
    """返回范围门店与展示名称。"""
    if scope_type == "group":
        return get_store_scope(db), "全国"
    if scope_type == "region":
        return get_store_scope(db, region=scope_value), f"{scope_value}区域"
    stores = get_store_scope(db, store_id=scope_value)
    return stores, (stores[0].name if stores else scope_value)


def _review_snapshots(db: Session, stores: list[Store], start: date, end: date):
    """同一次查询同时供报告汇总和门店排名使用。"""
    store_map = {s.id: s for s in stores}
    store_ids = list(store_map)

    def period(first, last):
        rows = db.execute(
            select(DailyMetric.store_id, DailyMetric.revenue, DailyMetric.orders,
                   DailyMetric.traffic, DailyMetric.waste_cost)
            .where(DailyMetric.biz_date.between(first, last), DailyMetric.store_id.in_(store_ids))
        ).all()
        if not rows:
            return None, {}
        totals = {}
        # 保留原始行序汇总，避免逐店舍入后累加改变金额或排名。
        for sid, revenue, orders, traffic, _ in rows:
            if sid not in totals:
                totals[sid] = dict(revenue=0.0, orders=0, traffic=0)
            slot = totals[sid]
            slot["revenue"] += float(revenue)
            slot["orders"] += int(orders)
            slot["traffic"] += int(traffic)
        snapshot = aggregate_snapshots([{
            "revenue": sum(float(r[1]) for r in rows),
            "orders": sum(int(r[2]) for r in rows),
            "traffic": sum(int(r[3]) for r in rows),
            "waste_cost": sum(float(r[4]) for r in rows),
            "table_count": sum(store_map[r[0]].table_count for r in rows),
        }])
        return snapshot, totals

    current, target = period(start, end)
    if current is None:
        return None, None, []
    if start == end:
        prev, _ = get_baseline_same_weekday(db, start, store_ids=list(target), store_map=store_map)
        baseline = aggregate_snapshots(list(prev.values())) if prev else None
    else:
        baseline, prev = period(*get_prev_period(start, end))
    baseline_rev = {sid: snap["revenue"] for sid, snap in prev.items()}
    items: list[dict] = []
    for sid, t in target.items():
        base_rev = baseline_rev.get(sid)
        chg = round((t["revenue"] - base_rev) / base_rev * 100, 2) if base_rev else None
        items.append({
            "store_id": sid, "store_name": store_map[sid].name, "region": store_map[sid].region,
            "city": store_map[sid].city, "store_format": store_map[sid].store_format,
            "revenue": round(t["revenue"], 2), "orders": t["orders"], "traffic": t["traffic"],
            "revenue_chg": chg,
        })
    return current, baseline, items


def _cause_actions(causes: list[dict]) -> list[str]:
    """按主因出现条数取 TOP2 生成行动建议。"""
    actions: list[str] = []
    for c in causes[:2]:
        for a in ACTION_LIBRARY.get(c["cause_category"], []):
            if a not in actions:
                actions.append(a)
    if not actions:
        actions = [
            "保持日常经营监控，重点关注周末高峰排班与短保食材库存；",
            "按周复盘同星期基线变化，发现连续 2 日异常及时上报区域运营。",
        ]
    return actions[:4]


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)


def _clean_insight(text: str) -> str:
    """清洗大模型输出的“智能解读”：去掉代码块围栏与标题行，只保留要点文本，限制长度。"""
    cleaned = _FENCE_RE.sub("", (text or "").strip()).strip()
    kept = [ln.rstrip() for ln in cleaned.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    return "\n".join(kept).strip()[:600]


def generate_review(
    db: Session,
    *,
    scope_type: str = "group",
    scope_value: str = "",
    period_type: str = "daily",
    end_date: date | None = None,
    gateway: LLMGateway | None = None,
    use_llm: bool = True,
    persist: bool = True,
) -> dict:
    """生成经营复盘报告并落库。

    Args:
        db: 数据库会话
        scope_type: group（全国）| region（区域）| store（门店）
        scope_value: 区域名称或门店 ID
        period_type: daily（日报，默认数据截止日）| weekly（周报，最近 7 天）
        end_date: 截止日期，默认数据最新日期
        gateway: 大模型网关
        use_llm: 是否允许调用大模型润色报告

    Returns:
        报告字典（含 content_md / stats / model_mode）
    """
    gateway = gateway or llm_gateway
    stores, scope_label = _load_scope_stores(db, scope_type, scope_value)
    if not stores:
        raise ValueError(f"范围内没有门店：{scope_type}/{scope_value}")
    end = end_date or db.scalar(select(func.max(DailyMetric.biz_date)).where(
        DailyMetric.store_id.in_([s.id for s in stores]), DailyMetric.biz_date <= date.today()))
    if not end:
        raise ValueError("所选范围暂无经营数据")
    start = end - timedelta(days=6) if period_type == "weekly" else end

    target, base, store_changes = _review_snapshots(db, stores, start, end)
    if target is None:
        raise ValueError(f"{start} ~ {end} 范围内没有经营数据，无法生成复盘")
    changes = compute_changes(target, base) if base else {}
    store_ids = [item["store_id"] for item in store_changes]
    covered = len(store_ids)
    coverage = f"{covered} 家" if covered == len(stores) else f"{covered}/{len(stores)} 家（部分上报）"

    # 异常诊断汇总
    recs = list(db.scalars(select(DiagnosisRecord).where(
        DiagnosisRecord.biz_date >= start, DiagnosisRecord.biz_date <= end,
        DiagnosisRecord.store_id.in_(store_ids),
    )).all())
    flagged_stores = {r.store_id for r in recs}
    causes_map: dict[str, dict] = {}
    for r in recs:
        slot = causes_map.setdefault(r.cause_category, {"cause_category": r.cause_category, "rule_name": r.rule_name, "count": 0, "stores": set()})
        slot["count"] += 1
        slot["stores"].add(r.store_id)
    causes = sorted(causes_map.values(), key=lambda x: -x["count"])
    high_stores = {r.store_id for r in recs if r.severity == "高"}

    valid_chg = [s for s in store_changes if s["revenue_chg"] is not None]
    losers = sorted((s for s in valid_chg if s["revenue_chg"] < 0), key=lambda s: s["revenue_chg"])[:5]
    winners = sorted((s for s in valid_chg if s["revenue_chg"] > 0), key=lambda s: s["revenue_chg"], reverse=True)[:5]

    # 排班与推送执行
    advices = list(db.scalars(select(ScheduleAdvice).where(
        ScheduleAdvice.biz_date >= start, ScheduleAdvice.biz_date <= end,
        ScheduleAdvice.store_id.in_(store_ids),
    )).all())
    advice_count = len(advices)
    pushed_count = sum(1 for a in advices if a.pushed)

    # 采纳率（全部历史记录，跨范围维持稳定口径；范围内展示区间内采纳）
    handled = [r for r in recs if r.adopted is not None]
    adopted = [r for r in handled if r.adopted is True]

    period_label = "日报" if period_type == "daily" else "周报"
    title = f"{scope_label}{period_label}经营复盘（{start.month}月{start.day}日{'–' + str(end.month) + '月' + str(end.day) + '日' if period_type == 'weekly' else ''}）"
    baseline_name = "同星期基线" if start == end else "上一周期（前 7 天）"

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"> 报告周期：{start.isoformat()} ~ {end.isoformat()} ｜ 覆盖门店：{coverage} ｜ 数据来源：POS / 库存系统（口径见知识库《核心经营指标口径说明》）")
    lines.append("")
    lines.append("## 一、经营概览")
    lines.append("")
    lines.append(f"| 指标 | 本期 | {baseline_name} | 变化 |")
    lines.append("| --- | --- | --- | --- |")
    for m, label in [("revenue", "营业额"), ("orders", "订单量"), ("traffic", "客流"), ("avg_ticket", "客单价"), ("table_turnover", "翻台率"), ("conversion_rate", "成交转化率"), ("waste_rate", "损耗率")]:
        chg_key = CHG_KEY_BY_METRIC.get(m, m + "_chg")
        val = fmt_money_exact(target[m]) if m == "revenue" else (f"¥{target[m]:.1f}" if m == "avg_ticket" else (f"{target[m]:,.0f}" if m in ("orders", "traffic") else (f"{target[m]:.1f}%" if m in ("waste_rate", "conversion_rate") else f"{target[m]:.2f}")))
        base_val = "—"
        if base:
            base_val = fmt_money_exact(base[m]) if m == "revenue" else (f"¥{base[m]:.1f}" if m == "avg_ticket" else (f"{base[m]:,.0f}" if m in ("orders", "traffic") else (f"{base[m]:.1f}%" if m in ("waste_rate", "conversion_rate") else f"{base[m]:.2f}")))
        chg_text = fmt_pp(changes.get(chg_key)) if m == "waste_rate" else fmt_pct(changes.get(chg_key))
        lines.append(f"| {label} | {val} | {base_val} | {chg_text} |")
    lines.append("")
    rev_chg = changes.get("revenue_chg")
    terse = f"本期{scope_label}实现营业额 **{fmt_money_exact(target['revenue'])}**，较{baseline_name} **{fmt_pct(rev_chg)}**；客流 {fmt_pct(changes.get('traffic_chg'))}、客单价 {fmt_pct(changes.get('ticket_chg'))}。"
    lines.append(terse)
    lines.append("")
    lines.append("## 二、异常诊断摘要")
    lines.append("")
    if recs:
        lines.append(f"本周期共 **{len(flagged_stores)}** 家门店命中异常规则（记录 {len(recs)} 条），其中高风险门店 **{len(high_stores)}** 家、待处理 **{sum(1 for r in recs if r.status == '待处理')}** 条。")
        lines.append("")
        lines.append("**主因分布**")
        for c in causes:
            lines.append(f"- **{c['rule_name']}**（{c['cause_category']}）：{c['count']} 条记录，涉及 {len(c['stores'])} 家门店")
        lines.append("")
        if losers and len(stores) > 1:
            lines.append("**营业额下滑门店 TOP5**")
            lines.append("")
            lines.append("| 门店 | 区域 | 营业额 | 营业额变化 |")
            lines.append("| --- | --- | --- | --- |")
            main_cause_by_store: dict[str, str] = {}
            for r in sorted(recs, key=lambda x: {"高": 0, "中": 1, "低": 2}.get(x.severity, 3)):
                main_cause_by_store.setdefault(r.store_id, r.rule_name)
            for s in losers:
                cause_tag = f"（{main_cause_by_store[s['store_id']]}）" if s["store_id"] in main_cause_by_store else ""
                lines.append(f"| {s['store_name']}{cause_tag} | {s['region']}·{s['city']} | {fmt_money_exact(s['revenue'])} | {fmt_pct(s['revenue_chg'])} |")
            lines.append("")
    else:
        lines.append("本周期未找到命中异常规则的诊断记录。")
        lines.append("")
    if winners and len(stores) > 1:
        lines.append("**表现较好门店 TOP5**")
        lines.append("")
        lines.append("| 门店 | 区域 | 营业额 | 营业额变化 |")
        lines.append("| --- | --- | --- | --- |")
        for s in winners:
            lines.append(f"| {s['store_name']} | {s['region']}·{s['city']} | {fmt_money_exact(s['revenue'])} | {fmt_pct(s['revenue_chg'])} |")
        lines.append("")
    lines.append("## 三、排班与备货执行")
    lines.append("")
    lines.append(f"- 本周期生成排班与备货建议 **{advice_count}** 份，已推送企业微信 **{pushed_count}** 份。")
    if handled:
        lines.append(f"- 本周期诊断记录已处理 {len(handled)} 条，其中采纳 **{len(adopted)}** 条（采纳率 {len(adopted) / len(handled) * 100:.1f}%）。")
    else:
        lines.append("- 本周期诊断记录尚无采纳反馈，建议区域运营在「异常诊断」页逐条确认。")
    lines.append("")
    lines.append("## 四、行动建议")
    lines.append("")
    for i, action in enumerate(_cause_actions(causes), start=1):
        lines.append(f"{i}. {action}")
    lines.append("")
    lines.append("## 附：指标口径")
    lines.append("")
    lines.append("- 营业额=POS 实收（扣除折扣）；客单价=营业额÷订单量；翻台率=订单量÷桌数；转化率=订单量÷客流；损耗率=报损金额÷营业额。")
    lines.append("- 日报对比前 4 个同星期几的均值，周报对比紧邻的前 7 天。")
    lines.append("- 数值来自门店 POS / 库存系统统一口径层，可按门店与日期追溯。")

    content_md = "\n".join(lines)
    model_mode = "rule"

    stats = {
        "scope_type": scope_type, "scope_value": scope_value, "scope_label": scope_label,
        "period_type": period_type, "start": start.isoformat(), "end": end.isoformat(),
        "store_count": covered, "scope_count": len(stores),
        "target": target, "baseline": base, "changes": {k: v for k, v in changes.items() if v is not None},
        "anomaly": {
            "flagged_stores": len(flagged_stores), "records": len(recs), "high_stores": len(high_stores),
            "causes": [{"cause_category": c["cause_category"], "rule_name": c["rule_name"], "count": c["count"]} for c in causes],
        },
        "losers": losers, "winners": winners,
        "advice_count": advice_count, "pushed_count": pushed_count,
        "handled": len(handled), "adopted": len(adopted),
    }

    # 可选：大模型只生成简短的「智能解读」要点；正文表格、数字与口径由确定性模板保证，
    # 避免整篇重写耗时过长（实测整篇润色 ~52s、输出 2300+ tokens，且易改写口径或漏表格）与数字漂移。
    if use_llm:
        facts = {
            "scope": scope_label, "period": f"{start.isoformat()} ~ {end.isoformat()}", "store_count": covered, "scope_count": len(stores),
            "period_type": "日报（单日对比同星期基线）" if period_type == "daily" else "周报（对比紧邻上一周期）",
            "kpi": {k: target.get(k) for k in ("revenue", "orders", "traffic", "avg_ticket", "table_turnover", "conversion_rate", "waste_rate")},
            "changes": {k: v for k, v in changes.items() if v is not None},
            "anomaly": stats["anomaly"],
            "losers": [{k: s.get(k) for k in ("store_name", "region", "revenue", "revenue_chg")} for s in losers],
            "winners": [{k: s.get(k) for k in ("store_name", "region", "revenue", "revenue_chg")} for s in winners],
            "advice": {"generated": advice_count, "pushed": pushed_count, "handled": len(handled), "adopted": len(adopted)},
        }
        system = (
            "你是连锁餐饮集团的经营分析专家。请基于【事实数据】写出这份经营复盘的核心提示："
            "只输出 2–3 条以“- ”开头的 Markdown 列表要点，总字数不超过 160 字，结论先行、可执行；"
            "只可引用事实数据中出现的数字与门店名，不得编造或推算新数字；"
            "口径用语与数据一致（日报单日对比写“较同星期基线”，周报写“较上一周期”），不要用“同比/环比”；"
            "全部使用中文，不出现英文字段名（如 flagged、causes、changes）；anomaly.causes 里的 count 是诊断记录条数，不要改写成门店家数；"
            "不要输出标题、表格、代码块或额外解释。"
        )
        user = "【事实数据（JSON）】\n" + json.dumps(facts, ensure_ascii=False, default=str)
        result = gateway.generate_text("review_report", system, user, context=json.dumps(facts, ensure_ascii=False, default=str))
        insight = _clean_insight(result.text) if result and result.text else ""
        if insight:
            model_mode = result.provider
            content_md = content_md.replace("## 一、经营概览", f"## 智能解读\n\n{insight}\n\n## 一、经营概览", 1)

    if not persist:
        return dict(title=title, content_md=content_md, stats=stats, model_mode=model_mode)
    report = ReviewReport(
        scope_type=scope_type, scope_value=scope_value, period_type=period_type,
        start_date=start, end_date=end, title=title, content_md=content_md,
        stats_json=json.dumps(stats, ensure_ascii=False, default=str), model_mode=model_mode,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    cache.invalidate_prefix("overview:")
    return report_to_dict(report, with_content=True)


def report_to_dict(report: ReviewReport, with_content: bool = True) -> dict:
    data = {
        "id": report.id, "scope_type": report.scope_type, "scope_value": report.scope_value,
        "period_type": report.period_type, "start_date": report.start_date.isoformat(),
        "end_date": report.end_date.isoformat(), "title": report.title,
        "stats": json.loads(report.stats_json), "model_mode": report.model_mode,
        "created_at": report.created_at.isoformat(timespec="seconds") if report.created_at else None,
    }
    if with_content:
        data["content_md"] = report.content_md
    return data


def list_reports(db: Session, limit: int = 20, *, scope_type: str | None = None,
                 scope_value: str | None = None, period_type: str | None = None) -> list[dict]:
    stmt = select(ReviewReport)
    scope = db.info.get("scope")
    if scope:
        stmt = stmt.filter_by(scope_type=scope.type, scope_value=scope.value)
    # Keep account restrictions and apply the UI selection before limiting history.
    if scope_type is not None:
        stmt = stmt.filter_by(scope_type=scope_type)
    if scope_value is not None:
        stmt = stmt.filter_by(scope_value=scope_value)
    if period_type is not None:
        stmt = stmt.filter_by(period_type=period_type)
    reports = list(db.scalars(stmt.order_by(ReviewReport.created_at.desc(), ReviewReport.id.desc()).limit(limit)).all())
    return [report_to_dict(r, with_content=False) for r in reports]


def get_report(db: Session, report_id: int) -> dict | None:
    report = db.get(ReviewReport, report_id)
    scope = db.info.get("scope")
    if scope and report and (report.scope_type, report.scope_value) != (scope.type, scope.value):
        return None
    return report_to_dict(report) if report else None
