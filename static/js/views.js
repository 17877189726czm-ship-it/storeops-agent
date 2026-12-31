/* ================= 门店经营智能体 · 六个业务视图 ================= */
"use strict";

const Views = {};

const ICON = {
  trend: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>`,
  search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>`,
  copy: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>`,
  up: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 10v10H4V10h3zm0 0l4-7a2 2 0 0 1 3 1.8V9h4.2a2 2 0 0 1 2 2.4l-1.3 6.2a2 2 0 0 1-2 1.4H7"/></svg>`,
  down: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 14V4h3v10h-3zm0 0l-4 7a2 2 0 0 1-3-1.8V15H5.8a2 2 0 0 1-2-2.4l1.3-6.2a2 2 0 0 1 2-1.4H17"/></svg>`,
  refresh: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>`,
  send: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg>`,
  calendar: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4M16 3v4M3 10h18"/></svg>`,
  alert: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3l9.5 17h-19L12 3z"/><path d="M12 9v5M12 17h.01"/></svg>`,
  book: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5v-16z"/><path d="M4 19a2 2 0 0 1 2-2h14"/></svg>`,
  doc: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M7 3h7l5 5v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v5h5M9 13h6M9 17h6"/></svg>`,
  download: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12"/><path d="M7 11l5 5 5-5"/><path d="M4 20h16"/></svg>`,
  clock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/></svg>`,
};

const HOLIDAY_RANGES_JS = [
  { name: "中秋节", start: "2026-09-25", end: "2026-09-27", factor: 1.15 },
  { name: "国庆节", start: "2026-10-01", end: "2026-10-07", factor: 1.28 },
  { name: "元旦", start: "2027-01-01", end: "2027-01-03", factor: 1.20 },
  { name: "春节", start: "2027-02-05", end: "2027-02-12", factor: 0.72 },
];
function holidayOf(iso) {
  return HOLIDAY_RANGES_JS.find((h) => iso >= h.start && iso <= h.end) || null;
}

/* ---------- 视图公共工具 ---------- */
function scopeQuery() {
  const p = new URLSearchParams();
  if (State.scope.type === "region") p.set("region", State.scope.value);
  if (State.scope.type === "store") p.set("store_id", State.scope.value);
  const s = p.toString();
  return s ? "?" + s : "";
}
function qaScopePayload() { return { type: State.scope.type, value: State.scope.value }; }
function scopeLabel() {
  if (State.scope.type === "region") return State.scope.value + "区域";
  if (State.scope.type === "store") {
    const st = (State.meta.stores || []).find((s) => s.id === State.scope.value);
    return st ? st.name : State.scope.value;
  }
  return "全国";
}
function roleLabel() { return State.role === "manager" ? "店长" : "区域运营"; }
function scopeHintText() {
  return `当前视角：${roleLabel()} · ${scopeLabel()}（数据范围由服务端强制过滤）`;
}
function highlightJson(obj) {
  let s = JSON.stringify(obj, null, 2).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  s = s.replace(/"([^"]+)":/g, '<span class="k">"$1"</span>:');
  s = s.replace(/: "([^"]*)"/g, ': <span class="s">"$1"</span>');
  s = s.replace(/: (-?\d+(?:\.\d+)?)/g, ': <span class="n">$1</span>');
  s = s.replace(/: (true|false|null)/g, ': <span class="b">$1</span>');
  s = s.replace(/([\[,]\s*)"([^"]*)"/g, '$1<span class="s">"$2"</span>');
  return s;
}
function fmtAdviceMoney(v) { return v === null || v === undefined ? "—" : "¥" + fmtNum(v, 0); }

/* =====================================================================
 * 1. 经营总览
 * ===================================================================== */
Views.overview = {
  async mount(root, task) {
    const requestScope = scopeQuery();
    const [ov, schedInit] = await Promise.all([
      api.get("/api/overview" + scopeQuery()),
      limitedAccount ? null : api.get("/api/scheduler/status").catch(() => null),
    ]);
    if (State.view !== "overview" || requestScope !== scopeQuery()) return;
    let sched = schedInit;
    const kpiIcon = {
      revenue: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19V5M4 19h16"/><path d="M8 15l4-4 3 2 5-6"/></svg>`,
      orders: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h4"/></svg>`,
      traffic: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 11a3 3 0 1 0 0-6M21 20a5.5 5.5 0 0 0-4-5.3"/></svg>`,
      avg_ticket: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 7h16v10H4z"/><path d="M8 12h8M12 9v6"/></svg>`,
      table_turnover: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v6h-6"/><circle cx="12" cy="12" r="2.5"/></svg>`,
      waste_rate: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/><path d="M10 11v6M14 11v6"/></svg>`,
    };
    const accents = { revenue: "", orders: "accent-teal", traffic: "accent-violet", avg_ticket: "accent-orange", table_turnover: "accent-teal", waste_rate: "accent-amber" };
    const kpiHtml = (ov.kpis || []).map((k) => `
      <div class="kpi-card ${accents[k.key] || ""}">
        <div class="kpi-top"><span class="kpi-label">${escapeHtml(k.label)}</span><span class="kpi-icon">${kpiIcon[k.key] || ""}</span></div>
        <div class="kpi-value">${escapeHtml(k.display)}</div>
        <div class="kpi-foot">
          <span class="chg-pill ${chgClass(k.chg)}">${chgArrow(k.chg)} ${escapeHtml(k.chg_display)}</span>
          <span>较同星期基线</span>
        </div>
      </div>`).join("");

    const top = (ov.anomalies && ov.anomalies.top) || [];
    const anomalyHtml = top.length ? `<div class="anomaly-list">${top.map((r) => {
      const cls = r.severity === "高" ? "high" : r.severity === "中" ? "mid" : "low";
      return `<div class="anomaly-row">
        <span class="sev-dot ${cls}"></span>
        <div class="anomaly-main">
          <div class="anomaly-name">${escapeHtml(r.store_name)} <span class="small muted">· ${escapeHtml(r.region)}</span></div>
          <div class="anomaly-sub">${escapeHtml(r.rule_name)}（${escapeHtml(r.severity)}） · 客流 ${fmtPct(r.traffic_chg)} · 客单价 ${fmtPct(r.ticket_chg)}</div>
        </div>
        <div class="anomaly-val"><span class="${chgClass(r.revenue_chg)}">${fmtPct(r.revenue_chg)}</span><div class="small muted">${fmtMoney(r.revenue)}</div></div>
      </div>`;
    }).join("")}</div>` : `<div class="empty-state" style="padding:26px 10px"><h4>当日无异常门店</h4><p>规则引擎未命中任何异动规则，经营整体平稳。</p></div>`;

    const ops = ov.ops || {};
    const hy = ov.anomalies ? ov.anomalies.by_severity || {} : {};
    root.innerHTML = `<div class="view">
      <section id="live-board"></section>
      <div class="kpi-grid">${kpiHtml}</div>
      <div class="grid g-2-1 mt16">
        <div class="panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>近 30 天营业额与客流走势</h3><div class="panel-sub">${ov.scope_label} · ${ov.date} 数据截止 · 日粒度</div></div></div>
          <div class="panel-body"><div class="chart-box" id="ov-trend"></div></div>
        </div>
        <div class="panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>${escapeHtml((ov.breakdown || {}).title || "分组对比")}</h3><div class="panel-sub">按${escapeHtml((ov.breakdown || {}).dimension || "")}拆解 · 悬停查看明细</div></div><button class="panel-link" data-nav="qa">去问数拆解 →</button></div>
          <div class="panel-body"><div class="chart-box" id="ov-break"></div></div>
        </div>
      </div>
      <div class="grid g-2-1 mt16">
        <div class="panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>异常门店 TOP5</h3><div class="panel-sub">${ov.date} 共 <b>${ov.anomalies.flagged_stores}</b> 家命中规则 · 高风险 ${hy["高"] || 0} 家 · 中风险 ${hy["中"] || 0} 家</div></div><button class="panel-link" data-nav="diagnosis">查看全部异常 →</button></div>
          <div class="panel-body">${anomalyHtml}</div>
        </div>
        <div class="panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>智能体运行指标</h3><div class="panel-sub">累计运行数据，用于迭代提示词与诊断规则</div></div></div>
          <div class="panel-body">
            <div class="ops-grid">
              <div class="ops-tile"><div class="label">问数命中率</div><div class="value">${ops.qa_total ? ops.qa_hit_rate + "%" : "—"}</div><div class="sub">累计 ${ops.qa_total} 次问数 · 命中 ${ops.qa_hits || 0} 次</div></div>
              <div class="ops-tile"><div class="label">诊断采纳率</div><div class="value">${ops.diag_adoption_rate === null || ops.diag_adoption_rate === undefined ? "—" : ops.diag_adoption_rate + "%"}</div><div class="sub">已处理 ${ops.diag_handled || 0} 条 · 采纳 ${ops.diag_adopted || 0} 条</div></div>
              <div class="ops-tile"><div class="label">排班建议推送</div><div class="value">${ops.advice_pushed || 0}<small style="font-size:12px;color:var(--muted);font-weight:500"> / ${ops.advice_total || 0}</small></div><div class="sub">已推送 / 已生成 · 企微消息 ${ops.wecom_messages || 0} 条</div></div>
              <div class="ops-tile"><div class="label">问数平均响应</div><div class="value">${ops.qa_total ? ops.qa_avg_latency_ms + "<small style=\"font-size:12px;color:var(--muted);font-weight:500\"> ms</small>" : "—"}</div><div class="sub">知识文档 ${ops.knowledge_docs || 0} 篇可检索</div></div>
            </div>
            <div class="quick-actions">
              <button class="btn btn-soft btn-sm" data-nav="qa">去问数</button>
              <button class="btn btn-sm" data-nav="diagnosis">诊断规则调优</button>
              <button class="btn btn-sm" data-nav="review">生成经营复盘</button>
            </div>
            <div class="sched-block" id="ov-sched"></div>
          </div>
        </div>
      </div>
    </div>`;

    mountMonitoring(root);
    LiveBoard.start(task?.restore);
    // 近 30 天趋势图
    const trend = ov.trend || [];
    if (trend.length) {
      initChart($("#ov-trend"), {
        backgroundColor: "transparent",
        tooltip: { trigger: "axis" },
        legend: { top: 0, right: 0, icon: "roundRect", itemWidth: 12, itemHeight: 6, textStyle: { color: "#64748B", fontSize: 11 } },
        grid: { left: 8, right: 16, top: 44, bottom: 8, containLabel: true },
        xAxis: { type: "category", data: trend.map((t) => t.label), axisLabel: { color: "#64748B", fontSize: 11, interval: Math.max(0, Math.ceil(trend.length / 10) - 1) }, axisLine: { lineStyle: { color: "#E2E8F0" } }, axisTick: { show: false } },
        yAxis: [
          { type: "value", name: "营业额(元)", nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { lineStyle: { color: "#EEF2F7" } }, axisLine: { show: false } },
          { type: "value", name: "客流(人)", nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { show: false }, axisLine: { show: false } },
        ],
        series: [
          { name: "营业额(元)", type: "bar", data: trend.map((t) => t.revenue), barMaxWidth: 14, itemStyle: { color: "#7FA6F2", borderRadius: [3, 3, 0, 0] } },
          { name: "客流(人)", type: "line", yAxisIndex: 1, smooth: true, symbol: "none", data: trend.map((t) => t.traffic), lineStyle: { width: 2.4, color: "#F08A3C" }, itemStyle: { color: "#F08A3C" } },
        ],
      });
    }
    // 拆解图
    const bd = ov.breakdown || { rows: [] };
    const rows = bd.rows || [];
    if (rows.length) {
      const maxVal = Math.max(...rows.map((r) => r.revenue || 0));
      const scale = bd.dimension === "weekday" || maxVal < 100000 ? 1 : 10000;
      const unitName = scale === 1 ? "元" : "万元";
      initChart($("#ov-break"), {
        backgroundColor: "transparent",
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
        grid: { left: 8, right: 16, top: 24, bottom: 8, containLabel: true },
        xAxis: { type: "category", data: rows.map((r) => r.name), axisLabel: { color: "#64748B", fontSize: 11, interval: 0, rotate: rows.length > 8 ? 30 : 0 }, axisLine: { lineStyle: { color: "#E2E8F0" } }, axisTick: { show: false } },
        yAxis: { type: "value", name: unitName, nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { lineStyle: { color: "#EEF2F7" } }, axisLine: { show: false } },
        series: [{
          name: "营业额(" + unitName + ")", type: "bar", barMaxWidth: 30,
          data: rows.map((r) => Math.round((r.revenue / scale) * 10) / 10),
          itemStyle: { color: "#2E6BE6", borderRadius: [5, 5, 0, 0] },
          label: { show: true, position: "top", color: "#64748B", fontSize: 10 },
        }],
      });
    }
    // 自动化任务：APScheduler 每日诊断 + 集团日报复盘（可手动立即执行）
    const schedBox = $("#ov-sched");
    const schedRunLine = (r) => {
      const d = r.detail || {};
      const text = r.job_name === "daily_diagnosis"
        ? `扫描 ${d.scanned ?? "—"} 家 · 命中 ${d.flagged_stores ?? "—"} 家`
        : (d.created === false ? `复用已有日报 #${d.report_id ?? "—"}` : `生成日报 #${d.report_id ?? "—"} · ${d.model_mode || "rule"}`);
      return `<div class="sched-run"><span class="dot ${r.status === "success" ? "ok" : "warn"}"></span><span class="sched-run-time">${escapeHtml((r.finished_at || r.started_at || "").slice(5, 16).replace("T", " "))}</span><span class="sched-run-name">${escapeHtml(r.job_label || r.job_name)}</span><span class="small muted">${escapeHtml(text)}${r.trigger === "manual" ? " · 手动" : ""}</span></div>`;
    };
    const renderSched = () => {
      if (!schedBox || !sched) return;
      const sc = sched.schedule || {};
      const badge = sched.running ? `<span class="tag tag-ok">已启用</span>` : (sched.enabled ? `<span class="tag tag-orange">已启用·未运行</span>` : `<span class="tag tag-gray">未启用</span>`);
      const next = sched.next_run_at ? `下次执行：${(sched.next_run_at || "").replace("T", " ")}` : "仅保留手动执行（POST /api/scheduler/run）";
      const cronText = sc.cron_text || "每日定时";
      const useLlmText = sc.use_llm ? "复盘含大模型智能解读" : "复盘使用规则模板";
      schedBox.innerHTML = `
        <div class="sched-head">
          <div class="sched-title">${ICON.clock}<span>自动化任务</span>${badge}</div>
          <button class="btn btn-sm" id="ov-sched-run">${ICON.refresh}<span>立即执行</span></button>
        </div>
        <div class="small muted">${escapeHtml(cronText)}（${escapeHtml(sc.timezone || "Asia/Shanghai")}）依次执行「异常诊断 → 集团日报复盘」· ${escapeHtml(useLlmText)} · ${escapeHtml(next)}</div>
        ${(sched.runs || []).length ? `<div class="sched-runs">${sched.runs.slice(0, 3).map(schedRunLine).join("")}</div>` : `<div class="small faint" style="margin-top:6px">暂无运行记录，点击「立即执行」可手动跑一次。</div>`}`;
      const btn = $("#ov-sched-run", schedBox);
      if (btn) btn.addEventListener("click", async () => {
        const original = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span><span>执行中…</span>`;
        try {
          const res = await api.post("/api/scheduler/run", {});
          const jobs = res.jobs || [];
          const ok = jobs.filter((j) => j.status === "success").length;
          const fail = jobs.length - ok;
          toast(`任务执行完成：成功 ${ok} 项${fail ? `，失败 ${fail} 项` : ""}（${res.duration_ms} ms）`, fail ? "warn" : "ok", 4200);
          sched = await api.get("/api/scheduler/status");
        } catch (err) { toast(err.message, "err"); }
        finally { btn.disabled = false; btn.innerHTML = original; renderSched(); }
      });
    };
    renderSched();
    $$("[data-nav]", root).forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.nav)));
  },
};

/* =====================================================================
 * 2. 经营问数
 * ===================================================================== */
Views.qa = {
  async mount(root, task) {
    const INTENT_LABEL = { inventory: "库存查询", metric_rank: "门店排行", metric_compare: "分组对比", metric_trend: "趋势分析", metric_query: "经营概况", diagnose: "异常归因", knowledge: "知识检索", schedule: "排班备货" };
    const cards = () => {
      if (engine.value === "chatflow") return [
        ["经营问数", "查询" + State.scope.value + "在" + State.meta.data_end + "的营业额"],
        ["制度查询", "按营销规范，门店打8.2折需要谁审批？"],
        ["排班备货", "帮" + State.scope.value + "生成明天的排班和备货建议"]
      ];
      return State.role === "manager" ? [
        ["经营概况", "本店昨天经营怎么样"], ["趋势分析", "本店近7天客流趋势"],
        ["智能排班","明天本店排班怎么安排"], ["库存查询","查询本店当前库存"]
      ] : [
        ["业绩排行", "昨天哪家店营业额最高？"], ["趋势分析","近7天营业额和客流趋势"],
        ["异常诊断","昨天哪些门店营业额下降超过20%？"], ["制度查询","门店折扣审批有什么规定？"]
      ];
    };
    const glyphs = [
      "M4 19v-6h4v6zm6 0V5h4v14zm6 0V9h4v10z",
      "M3 17l6-7 4 4 8-9m-6 0h6v6",
      "M12 4 2 20h20L12 4zm0 6v4m0 3v.2",
      "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14"
    ];
    const icon = path => `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
    root.innerHTML = `<div class="view"><div class="qa-layout">
      <div class="panel chat-panel">
        <div class="workflow-bar"><h2 id="task-title"></h2>
          <button id="toggle-board" class="chip" aria-controls="live-board" aria-expanded="false">看销售与库存</button>
          <button id="square-open" class="chip" aria-haspopup="dialog" hidden>Square 沙箱 · USD</button>
          <button id="show-context" class="chip" aria-haspopup="dialog">${ICON.search} 更多选项</button>
          <div id="qa-tools" hidden><button class="chip" data-insights>使用效果</button><button class="chip" data-history>建议记录</button>
            <button class="chip" data-notices>企微通知</button>
            <button class="chip" data-report>导出会话报告</button></div>
        </div>
        <section id="live-board"></section>
        <div class="chat-messages" id="qa-messages" role="log" aria-label="经营问数"></div>
        <div class="chat-input-wrap">
          <div class="chat-input-row">
            <textarea id="qa-input" class="chat-input" rows="1" maxlength="300" aria-label="输入经营问题" placeholder="问问营业额、客流或排班…"></textarea>
            <button class="btn btn-primary send-btn" id="qa-send" aria-label="发送问题" title="发送问题">${icon("M12 20V4m-7 7 7-7 7 7")}</button>
          </div>
          <div class="chat-hint"><span>Enter 发送 · Shift + Enter 换行</span><span id="qa-scope-hint"></span></div>
        </div>
      </div>
      <dialog class="qa-side" aria-label="对话详情">
        <div class="detail-heading">对话与设置<button id="close-context" aria-label="关闭详情">×</button></div>
        <div class="side-card"><div class="body engine-options"><label for="qa-engine">问数模式</label>
          <select id="qa-engine">
            <option value="standard">常规问数</option>
            <option value="local">本地工作流</option>
            ${State.chatflow ? '<option value="chatflow">Dify 云端工作流</option>' : ''}
          </select>
          <span id="workflow-hint" class="small muted"></span>
</div></div>
        <div class="side-card" id="workflow-stats" hidden>
          <div class="head">工作流累计统计</div>
          <div class="body small muted" aria-live="polite"></div>
        </div>
        <div class="side-card">
          <div class="head" style="justify-content:space-between">
            <span style="display:inline-flex;align-items:center;gap:6px">${ICON.search} 本轮结构化解析</span>
            <button class="panel-link" id="qa-reset" title="清空上下文，开始新话题">新对话</button>
          </div>
          <div class="body"><div class="json-view" id="qa-parsed">尚无提问，提问后展示 通义千问 / Dify 生成的结构化查询（无模型时由规则解析兜底）。</div><div class="scope-hint" id="qa-side-scope"></div></div>
        </div>
        <div class="side-card">
          <div class="head">${ICON.book} 示例问题</div>
          <div class="body"><div class="side-examples"></div></div>
        </div>
      </dialog>
    </div></div>`;

    const messagesEl = $("#qa-messages");
    const inputEl = $("#qa-input");
    const sendBtn = $("#qa-send");
    const engine = $("#qa-engine");
    const boardButton = $("#toggle-board");
    bindSquareQA(root, $("#square-open"));
    function showBoard(open) {
      $(".chat-panel",root).classList.toggle("show-board", open);
      boardButton.setAttribute("aria-expanded",String(open));
      boardButton.textContent = open ? "收起销售与库存" : "看销售与库存";
    }
    boardButton.onclick = () => showBoard(boardButton.getAttribute("aria-expanded") !== "true");
    const drawer = $(".qa-side", root);
    sendBtn.disabled = engine.disabled = $("#qa-reset").disabled = State.qaBusy;
    $("#show-context").onclick = () => drawer.showModal();
    $("#close-context").onclick = () => drawer.close();
    drawer.onclick = e => {
      if (e.target === drawer && e.clientX < drawer.getBoundingClientRect().left) drawer.close();
    };
    const tools = bindChatflowTools(root);
    tools.querySelector("[data-insights]").onclick = ()=>showInsights(inputEl);
    tools.querySelector("[data-notices]").onclick = ()=>showNotices();
    const stats = $("#workflow-stats");
    const updateStats = async () => {
      stats.hidden = limitedAccount || engine.value !== "local";
      if (stats.hidden) return;
      const body = $(".body", stats);
      try {
        const s = await api.get("/api/workflows/stats");
        body.textContent = s.total
          ? `共 ${s.total} 次 · 完成率 ${s.success_pct}% · 平均 ${s.avg_ms} ms。部分完成 ${s.counts.partial} 次，需补充信息 ${s.counts.clarify} 次。`
            + (s.feedback_count ? `已评价 ${s.feedback_count} 次，好评率 ${s.positive_pct}%。` : "暂无评价。")
          : "暂无工作流记录。";
        if (s.model?.calls) {
          const m = s.model;
          body.textContent += ' 最近 ' + m.window_runs + ' 次工作流中，模型请求 ' + m.calls
            + ' 次，失败率 ' + m.failure_pct + '%，重试 ' + m.retries + ' 次，平均 ' + m.avg_ms
            + ' ms。已报告 Token ' + (m.reported_tokens ?? '未知') + '（' + m.token_samples + ' 次有记录）。';
        }
      } catch { body.textContent = "统计暂不可用。"; }
    };
    const localExamples = [
      "昨天营业额最低的店是哪家，为什么？给出明天排班备货建议，再生成复盘",
      "对比上周与上上周的营业额和客单价",
      "近7天营业额趋势", "上周经营复盘", "巡店标准是什么"
    ];
    const refreshEngine = () => {
      const local = engine.value === "local";
      updateStats();
      const cloud = engine.value === "chatflow";
      tools.hidden = !cloud;
      $("#workflow-hint").textContent = cloud ? "Dify Cloud · 仅本店" :
        local ? "本地规则与知识库" : "跨周对比和复盘请选本地工作流";
      const cloudExamples = [`查询${State.scope.value}在${State.meta.data_end}的营业额`,
        "为什么下降？", "按营销规范，门店打8.2折需要谁审批？"];
      $(".qa-side .side-examples").innerHTML = (cloud ? cloudExamples : State.role === "manager"
        ? [...cards().map(c=>c[1]),"诊断本店昨天营业额下降原因","损耗率怎么算",local ? "本店上周经营复盘" : "本店近7天营业额趋势"]
        : [...cards().map(c=>c[1]), ...(local ? localExamples : ["近7天营业额趋势","巡店标准是什么","损耗率怎么算"])])
        .map(q => `<button class="side-example" data-ask="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join("");
    };
    const mode = new URLSearchParams(location.search).get("mode");
    engine.value = State.qaEngine || (mode === "chatflow" && State.chatflow ? "chatflow" : mode === "local" ? "local" : "standard");
    refreshEngine();
    engine.addEventListener("change", () => {
      const draft = inputEl.value;
      State.qaEngine = engine.value;
      updateScopeHint();
      refreshEngine();
      $("#qa-reset").click();
      inputEl.value = draft;
      inputEl.dispatchEvent(new Event("input"));
    });

    const updateScopeHint = () => {
      $("#task-title").textContent = State.role === "manager" ? "本店销售与库存" : "区域销售与库存";
      inputEl.placeholder = State.role === "manager" ? "例如，明天本店要备多少货？" : "例如，昨天哪家店营业额最低？";
      $("#qa-scope-hint").textContent = roleLabel() + " · " + scopeLabel() + (engine.value === "chatflow" ? " · 云端，仅限本店" : "");
      $("#qa-side-scope").textContent = `数据权限：${roleLabel()}仅可访问「${scopeLabel()}」范围；服务端对所有查询强制执行该范围过滤。`;
    };

    const welcomeHtml = () => `
      <div class="starters">
        <div class="starter-title"><strong>常用问题</strong>点一下就能查</div>
        <div class="prompt-grid">${cards().map(([title,q],i) => `
          <button class="prompt-card example-card" data-ask="${escapeHtml(q)}">
            <strong>${icon(title==="智能排班" ? "M3 6h18v15H3zM3 11h18M8 3v5m8-5v5" : title==="库存查询" ? "M3 7l9-4 9 4-9 5zM3 7v10l9 5 9-5V7M12 12v10" : glyphs[i])}${title}</strong>
            <span>${escapeHtml(q)}</span>
          </button>`).join("")}
        </div>
      </div>`;
    const turns = $("#turns");
    turns.onclick = e => {
      const button = e.target.closest("[data-turn]");
      if (!button) return;
      setMenu(false);
      messagesEl.children[Number(button.dataset.turn)]?.scrollIntoView({block:"start"});
    };
    function showTurns() {
      const questions = State.qaThread.map((msg,i)=> msg.role==="user" ?
        `<button data-turn="${i}" title="${escapeHtml(msg.text)}">${escapeHtml(msg.text)}</button>` : "").filter(Boolean);
      turns.innerHTML = questions.reverse().join("");
      $("#recent").hidden = !questions.length;
    }
    const metaBadges = (r) => {
      if (r.mode === "chatflow") return `<span class="tag tag-purple">Dify 云端工作流</span>
        <span class="tag tag-gray">${r.parsed.continued ? "连续追问" : "新对话"}</span>
        ${r.parsed.resolved_day ? `<span class="tag tag-gray">${r.parsed.date_source === "history" ? "沿用上轮日期" : "默认最新营业日"} ${escapeHtml(r.parsed.resolved_day)}</span>` : ""}
        <span class="small faint">${r.latency_ms} ms</span>`;
      const parseLabel = { rule: "规则解析", dify: "Dify 工作流解析", qwen: "通义千问解析" };
      let h = `<span class="tag tag-orange">${r.workflow_id ? "本地工作流" : INTENT_LABEL[r.intent] || r.intent}</span>`;
      h += `<span class="tag ${r.mode === "rule" ? "tag-gray" : "tag-purple"}">${parseLabel[r.mode] || r.mode}</span>`;
      if (r.narrative_mode && r.narrative_mode !== "rule") h += `<span class="tag tag-purple">解读：${r.narrative_mode === "dify" ? "Dify" : "通义千问"}</span>`;
      if (r.workflow_id) {
        const status = {success:"执行完成", partial:"部分完成", clarify:"需补充信息"};
        h += `<span class="tag ${r.hit ? "tag-ok" : "tag-mid"}">${status[r.status] || "未完成"}</span>`;
      } else h += r.hit ? `<span class="tag tag-ok">已命中经营数据</span>` : `<span class="tag tag-gray">未命中数据</span>`;
      if (r.scope_note) h += `<span class="tag tag-mid">已按角色范围过滤</span>`;
      h += `<span class="small faint" style="margin-left:auto">${r.latency_ms} ms</span>`;
      return h;
    };

    const assistantHtml = (msg, idx) => {
      const r = msg.res;
      let h = `<div class="msg msg-assistant"><div class="assistant-avatar">智</div><div class="msg-body"><div class="msg-card">`;
      h += `<details class="answer-info"><summary>${escapeHtml(scopeLabel())} · 查看回答详情</summary><div class="msg-meta">${metaBadges(r)}</div>`;
      if (r.workflow_id) {
        const names = {plan:"规划", summary:"总结", forecast:"客流预测", rank:"排名", query:"概况", compare:"周期对比", trend:"趋势", inventory:"库存", diagnosis:"诊断", schedule:"排班备货", review:"复盘", knowledge:"知识问答", retrieval:"检索"};
        const states = {success:"完成", empty:"无结果", blocked:"中止", failed:"失败"};
        const phases = [["context","日期与会话"],["rules","意图与规则"],["execution","执行与汇总"]];
        const metrics = r.timings ? phases.map(([key,label]) => {
          const ms = Number(r.timings[key]) || 0;
          return `<div style="display:grid;grid-template-columns:6em 1fr 6em;gap:8px;align-items:center">
            ${label}<progress style="width:100%;accent-color:#087f75" max="${Math.max(1,Number(r.latency_ms),ms)}" value="${ms}"></progress>
            <span style="text-align:right">${ms.toFixed(2)} ms</span></div>`;
        }).join("") : "";
        h += `<details class="msg-footnotes"><summary>执行记录 · ${r.steps.length} 步</summary>
          ${metrics}<div style="margin:8px 0">工具明细 · 已包含在阶段耗时内</div>${r.steps.map(s =>
          `<div>${escapeHtml(names[s.step] || s.step)} · ${escapeHtml(states[s.status] || s.status)} · ${escapeHtml(s.provider)} · ${s.ms} ms ${Number.isInteger(s.tokens) ? s.tokens + " tokens" : ""} ${escapeHtml([s.tool,s.store_id,s.date,s.target_date].filter(Boolean).join(" · "))}</div>`).join("")}
          <div>记录编号 ${escapeHtml(r.workflow_id)}</div></details>`;
      }
      h += `</details><div class="msg-text">${renderMarkdown(r.answer_md)}</div>`;
      if (r.visual_notice) h += `<p class="small muted">${escapeHtml(r.visual_notice)}</p>`;
      if (r.visual) h += `<section class="qa-viz" id="qa-viz-${idx}" aria-label="经营数据图表"></section>`;
      else {
        if (r.chart) h += `<div class="msg-chart" id="qa-chart-${idx}"></div>`;
        if (r.table && r.table.rows && r.table.rows.length) h += `<div class="msg-table">${renderDataTable(r.table)}</div>`;
      }
      if (r.citations && r.citations.length) h += `<div class="citations">${r.citations.map((c) => `<div class="citation"><b>[${c.index}] 《${escapeHtml(c.title)}》</b> · ${escapeHtml(c.doc_type)} · ${escapeHtml(c.source)}${c.chunk_id ? " · 段落 " + escapeHtml(c.chunk_id) : ""}</div>`).join("")}</div>`;
      if (msg.sourceNote) h += `<div class="live-note">${escapeHtml(msg.sourceNote)}</div>`;
      if (r.footnotes && r.footnotes.length) h += `<details class="msg-footnotes"><summary>口径与数据来源</summary>${r.footnotes.map((f) => `<div>· ${escapeHtml(f)}</div>`).join("")}</details>`;
      if (r.suggestions && r.suggestions.length) {
        h += `<div class="suggestion-chips">${r.suggestions.map((s) => s.type === "nav"
          ? `<button class="chip nav" data-nav="${escapeHtml(s.value)}">前往：${escapeHtml(s.label)}</button>`
          : `<button class="chip" data-ask="${escapeHtml(s.query)}">追问：${escapeHtml(s.label)}</button>`).join("")}</div>`;
      }
      if (!r.suggestions?.length && r.hit && !r.fallback) {
        const next = {inventory:["schedule","查看备货建议"], metric_rank:["diagnosis","查看异常门店"],
          metric_trend:["overview","查看销售与客流"], metric_query:["overview","查看经营明细"],
          diagnose:["review","查看日报与周报"], schedule:["schedule","查看排班备货"]}[r.intent];
        if (next) h += `<div class="suggestion-chips"><button class="chip nav" data-nav="${next[0]}">${next[1]} →</button></div>`;
      }
      h += decisionHtml(r,idx);
      h += assessmentHtml(r,idx);
      h += `<div class="msg-actions">
        <button class="icon-btn ${r.feedback === "up" ? "active-up" : ""}" data-fb="up" data-log="${r.log_id}" data-idx="${idx}" title="回答有帮助">${ICON.up}</button>
        <button class="icon-btn ${r.feedback === "down" ? "active-down" : ""}" data-fb="down" data-log="${r.log_id}" data-idx="${idx}" title="回答不准确">${ICON.down}</button>
        <button class="icon-btn" data-copy="${idx}" title="复制解读">${ICON.copy}</button>
        <button class="icon-btn" data-export="md" data-idx="${idx}" title="导出 Markdown">${ICON.doc}</button>
        <button class="icon-btn" data-export="csv" data-idx="${idx}" title="导出 CSV">${ICON.download}</button>
        <span class="small faint" style="margin-left:6px">${r.mode === "chatflow" ? "云端回复 · 请核对数据与引用" : r.hit ? "基于经营数据生成，可按口径追溯" : "未取到数据，建议换个问法"}</span>
      </div></div></div></div>`;
      return h;
    };

    const scrollBottom = () => { messagesEl.scrollTop = messagesEl.scrollHeight; };

    const renderThread = (from = 0) => {
      showBoard(false);
      showTurns();
      $(".chat-panel",root).classList.toggle("blank", !State.qaThread.length);
      // 追加问题或替换末尾的等待提示时，保留历史图表及其交互状态。
      if (!from) {
        disposeCharts();
        messagesEl.replaceChildren();
      } else if (messagesEl.children.length === from + 1) {
        messagesEl.lastElementChild.remove();
      } else if (messagesEl.children.length !== from) {
        return renderThread();
      }
      if (!State.qaThread.length) { messagesEl.innerHTML = welcomeHtml(); return; }
      const tail = State.qaThread.slice(from);
      messagesEl.insertAdjacentHTML("beforeend", tail.map((msg, offset) => {
        const idx = from + offset;
        if (msg.role === "user") return `<div class="msg msg-user"><div class="bubble">${escapeHtml(msg.text)}</div></div>`;
        if (msg.pending) return `<div class="msg msg-assistant"><div class="assistant-avatar">智</div><div class="msg-body"><div class="msg-card"><div class="typing"><i></i><i></i><i></i></div><div class="small muted" style="margin-top:4px">正在解析问题、查询经营数据…</div></div></div></div>`;
        if (msg.error) return `<div class="msg msg-assistant"><div class="assistant-avatar">智</div><div class="msg-body"><div class="msg-card"><div class="msg-text"><p><b>本次查询未完成</b> · ${escapeHtml(msg.error)}</p>
          ${msg.retry ? `<button class="chip" data-ask="${escapeHtml(msg.query)}">重新发送问题</button>` : ""}
          ${msg.restart && idx === State.qaThread.length - 1 ? `<button class="chip" data-restart-draft="${idx}">新对话中编辑原问题</button>` : ""}
          <button class="chip" data-edit="${idx}">修改问题</button>${assessmentHtml(msg.failedReply,idx)}</div></div></div></div>`;
        return assistantHtml(msg, idx);
      }).join(""));
      tail.forEach((msg, offset) => {
        const idx = from + offset;
        if (msg.res?.visual) {
          mountQaVisual(document.getElementById("qa-viz-" + idx), msg);
        } else if (msg.role === "assistant" && msg.res && msg.res.chart) {
          const dom = document.getElementById("qa-chart-" + idx);
          if (dom) initChart(dom, msg.res.chart);
        }
      });
    };

    const setParsed = (res) => {
      $("#qa-parsed").innerHTML = highlightJson(res.parsed);
    };

    const ask = async (text) => {
      const q = (text || "").trim();
      if (!q || State.qaBusy) return;
      State.qaBusy = true;
      $("#new-chat").disabled = true;
      State.qaThread.push({ role: "user", text: q });
      const pending = { role: "assistant", pending: true, query: q };
      State.qaThread.push(pending);
      renderThread(State.qaThread.length - 2); scrollBottom();
      sendBtn.disabled = true;
      engine.disabled = true;
      $("#qa-reset").disabled = true;
      try {
        const path = engine.value === "chatflow" ? "/api/workflows/chatflow" :
          engine.value === "local" ? "/api/workflows/run?local_only=true" : "/api/qa/ask";
        const res = await api.post(path, {
          query: q,
          session_id: State.qaSessionId,
          role: State.role === "manager" ? "manager" : "ops",
          scope: qaScopePayload(),
        }, path === "/api/qa/ask" ? (preview, delta) => {
          if (!root.contains(inputEl) || !State.qaThread.includes(pending)) return;
          const card = messagesEl.lastElementChild?.querySelector(".msg-card");
          if (!card) return;
          if (delta !== undefined) {
            const hint = card.querySelector(".qa-stream-text");
            if (hint) {
              if (!hint.dataset.started) {
                hint.dataset.started = "1";
                hint.className = "qa-stream-text";
                hint.textContent = "";
              }
              hint.append(delta);
            }
            return;
          }
          const info = document.createElement("div");
          info.style.whiteSpace = "pre-wrap";
          info.textContent = preview.replace(/\*\*/g, "").split("\n>")[0].trim();
          card.replaceChildren(info);
          const hint = document.createElement("p");
          hint.className = "small muted qa-stream-text";
          hint.style.whiteSpace = "pre-wrap";
          hint.textContent = "已查到经营数据，正在生成解读…";
          card.append(hint);
        } : undefined);
        Object.assign(pending, qaReplyState(res));
        if (State.qaThread.includes(pending)) pending.sourceNote = LiveBoard.note();
        if (res.workflow_id) updateStats();
        if (root.contains(inputEl) && State.qaThread.includes(pending)) setParsed(res);
      } catch (err) {
        Object.assign(pending, qaFailureState(err, engine.value === "chatflow"));
      } finally {
        State.qaBusy = false;
        $("#new-chat").disabled = false;
        if (!root.contains(inputEl) && State.view === "qa") {
          mountCurrentView();
        }
        sendBtn.disabled = false;
        engine.disabled = false;
        if (!root.contains(inputEl)) return;
        if ($("#qa-reset")) $("#qa-reset").disabled = false;
        if (!State.qaThread.includes(pending)) return;
        renderThread(State.qaThread.indexOf(pending));
        if (messagesEl.lastElementChild.offsetHeight > messagesEl.clientHeight) messagesEl.lastElementChild.scrollIntoView({block:"start"});
        else scrollBottom();
        if (matchMedia("(pointer:fine)").matches) inputEl.focus({preventScroll:true});
      }
    };

    const submit = () => {
      if (State.qaBusy) return toast("上一条问题正在处理中，已保留草稿","warn");
      const text = inputEl.value;
      if (!text.trim()) { toast("请输入问题", "warn"); return; }
      State.qaDraft = ""; inputEl.value = ""; inputEl.style.height = "auto";
      ask(text);
    };

    messagesEl.addEventListener("click", async (e) => {
      const assessment = e.target.closest("[data-assess]");
      if (assessment) return saveAssessment(assessment);
      const notice = e.target.closest("[data-notice]");
      if (notice) return previewNotice(notice);
      const choice = e.target.closest("[data-choice]");
      if (choice) return saveChoice(choice);
      const restart = e.target.closest("[data-restart-draft]");
      const edit = restart || e.target.closest("[data-edit]");
      if (edit) {
        if (State.qaBusy) return toast("上一条问题正在处理中","warn");
        if (inputEl.value.trim()) return toast("请先处理输入框中的草稿","warn");
        const idx = Number(edit.dataset.restartDraft ?? edit.dataset.edit);
        if (restart && idx !== State.qaThread.length-1) return toast("已有后续对话，请使用修改问题","warn");
        const question = State.qaThread[idx].query;
        if (restart) {
          if (!confirm("将清空当前对话并把原问题填入草稿。需要保留记录时请先导出会话报告。")) return;
          $("#qa-reset").click();
        }
        inputEl.value = question;
        inputEl.dispatchEvent(new Event("input"));
        inputEl.focus();
        return;
      }
      const askBtn = e.target.closest("[data-ask]");
      if (askBtn) {
        if (State.qaBusy) return toast("上一条问题正在处理中","warn");
        ask(askBtn.dataset.ask); return;
      }
      const navBtn = e.target.closest("[data-nav]");
      if (navBtn) { switchView(navBtn.dataset.nav); return; }
      const fbBtn = e.target.closest("[data-fb]");
      if (fbBtn) {
        const idx = Number(fbBtn.dataset.idx);
        const msg = State.qaThread[idx];
        if (!msg || !msg.res) return;
        try {
          await api.post(`/api/qa/logs/${fbBtn.dataset.log}/feedback`, { feedback: fbBtn.dataset.fb });
          msg.res.feedback = fbBtn.dataset.fb;
          if (msg.res.workflow_id) updateStats();
          const actions = fbBtn.closest(".msg-actions");
          $$(".icon-btn[data-fb]", actions).forEach((b) => {
            b.classList.toggle("active-up", b.dataset.fb === "up" && msg.res.feedback === "up");
            b.classList.toggle("active-down", b.dataset.fb === "down" && msg.res.feedback === "down");
          });
          toast(fbBtn.dataset.fb === "up" ? "感谢反馈，已记录为“有帮助”" : "已记录反馈，我们会持续优化解析与话术", "ok");
        } catch (err) { toast(err.message, "err"); }
        return;
      }
      const copyBtn = e.target.closest("[data-copy]");
      if (copyBtn) {
        const msg = State.qaThread[Number(copyBtn.dataset.copy)];
        if (!msg || !msg.res) return;
        try { await navigator.clipboard.writeText(msg.res.answer_md); toast("已复制解读内容", "ok"); }
        catch (err) { toast("复制失败，请手动选择文本复制", "warn"); }
        return;
      }
      const expBtn = e.target.closest("[data-export]");
      if (expBtn) {
        const msg = State.qaThread[Number(expBtn.dataset.idx)];
        if (!msg || !msg.res) return;
        const fmt = expBtn.dataset.export;
        const tbl = msg.res.table || {};
        try {
          const name = await downloadFile("/api/qa/export", {
            method: "POST",
            body: {
              format: fmt,
              query: msg.query || "",
              answer_md: msg.res.answer_md || "",
              columns: tbl.columns || [],
              rows: tbl.rows || [],
            },
            fallback: `问数结果.${fmt}`,
          });
          toast(`已导出 ${fmt.toUpperCase()} 文件：${name}`, "ok");
        } catch (err) { toast(err.message, "err"); }
      }
    });

    sendBtn.addEventListener("click", submit);
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); submit(); }
    });
    inputEl.addEventListener("input", () => {
      State.qaDraft = inputEl.value;
      inputEl.style.height = "auto";
      inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
    });
    $("#qa-reset").addEventListener("click", async () => {
      if (State.qaBusy) return;
      drawer.close();
      inputEl.value = State.qaDraft = "";
      inputEl.style.height = "auto";
      api.post(`/api/qa/sessions/${State.qaSessionId}/reset`).catch(() => {});
      State.qaSessionId = "web-" + Math.random().toString(36).slice(2, 10);
      State.qaThread = [];
      $("#qa-parsed").textContent = "新对话已开始，提问后展示结构化解析。";
      renderThread();
      toast("已开始新对话，上下文已清空", "ok");
    });
    $(".qa-side .side-examples", root).addEventListener("click", e => {
      const item = e.target.closest("[data-ask]");
      if (item) { drawer.close(); ask(item.dataset.ask); }
    });

    inputEl.value = State.qaDraft || "";
    inputEl.dispatchEvent(new Event("input"));
    renderThread();
    updateScopeHint();
    LiveBoard.start(task?.restore);
    const latestReply = State.qaThread.slice().reverse().find(m => m.res);
    if (latestReply) { setParsed(latestReply.res); scrollBottom(); }

    return {
      refreshScopeHint() {
        drawer.close();
        inputEl.value = State.qaDraft = "";
        inputEl.style.height = "auto";
        refreshEngine();
        updateScopeHint();
        LiveBoard.start();
        $("#qa-parsed").textContent = "范围已切换，请重新提问。";
        renderThread();
      },
    };
  },
};

/* =====================================================================
 * 3. 异常诊断
 * ===================================================================== */
Views.diagnosis = {
  async mount(root, task, active) {
    const focus = task && State.meta.stores.find(store => store.id === task.storeId &&
      (State.scope.type === "region" ? store.region === State.scope.value : store.id === State.scope.value));
    if (task && !focus) throw new Error("当前范围找不到所选门店，请返回首页重新选择。");
    let requestId = 0;
    const dataEnd = State.meta.data_end;
    const viewState = { date: dataEnd, severity: "", rule: "", status: "", keyword: "" };
    const dates = [];
    for (let i = 0; i < 7; i++) dates.push(addDays(dataEnd, -i));

    if (focus && /^\d{4}-\d{2}-\d{2}$/.test(task.day)) {
      viewState.date = task.day;
      if (!dates.includes(task.day)) dates.push(task.day);
    }
    const METRIC_LABEL = {
      revenue: "营业额", orders: "订单量", traffic: "客流", avg_ticket: "客单价", table_turnover: "翻台率", conversion_rate: "转化率",
      waste_rate: "损耗率", revenue_chg: "营业额变化", orders_chg: "订单量变化", traffic_chg: "客流变化", ticket_chg: "客单价变化",
      turnover_chg: "翻台率变化", conversion_chg: "转化率变化", waste_rate_diff: "损耗率变化",
    };
    const OP_TEXT = { "<": "＜", "<=": "≤", ">": "＞", ">=": "≥" };

    root.innerHTML = `<div class="view">
      <div class="view-toolbar">
        <div class="toolbar-group">
          <span class="toolbar-label">诊断日期</span>
          <select class="select" id="dg-date">${dates.map((d) => `<option value="${d}">${dateCN(d)} ${weekdayCN(d)}${d === dataEnd ? "（数据截止日）" : ""}</option>`).join("")}</select>
          <span class="tag tag-gray">范围：${escapeHtml(focus ? focus.name+" · "+focus.id : scopeLabel())}</span>
          ${focus ? '<button class="btn btn-sm" id="dg-back">返回明细</button>' : ""}
        </div>
        <div class="toolbar-group">
          <button class="btn" id="dg-rules-toggle">诊断规则（<span id="dg-rule-count">6</span>）</button>
          <button class="btn btn-primary" id="dg-run">${ICON.refresh}<span>重新扫描诊断</span></button>
        </div>
      </div>
      ${focus ? '<section class="store-finding" id="dg-focus" aria-live="polite">正在核对本店异常记录…</section>' : ""}
      <div class="mini-stats" id="dg-stats">${[1, 2, 3, 4, 5].map(() => `<div class="mini-stat"><div class="skeleton" style="height:14px;width:60%"></div><div class="skeleton" style="height:26px;width:50%;margin-top:8px"></div></div>`).join("")}</div>
      <div class="grid g-1-2 mb14">
        <div class="panel"><div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>主因分布</h3><div class="panel-sub">命中规则条数（同一门店可命中多条）</div></div></div><div class="panel-body"><div class="chart-box short" id="dg-cause-chart"></div></div></div>
        <div class="panel"><div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>近 7 日异常门店数</h3><div class="panel-sub">按日去重门店数 · 观察异动是否扩散</div></div></div><div class="panel-body"><div class="chart-box short" id="dg-trend-chart"></div></div></div>
      </div>
      <div class="panel mb14">
        <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>异常门店明细</h3><div class="panel-sub" id="dg-records-sub">加载中…</div></div></div>
        <div class="panel-body">
          <div class="filter-bar">
            <select class="select" id="dg-f-sev"><option value="">全部严重度</option><option value="高">高</option><option value="中">中</option><option value="低">低</option></select>
            <select class="select" id="dg-f-rule"><option value="">全部主因类型</option></select>
            <select class="select" id="dg-f-status"><option value="">全部状态</option><option value="待处理">待处理</option><option value="已采纳">已采纳</option><option value="已忽略">已忽略</option><option value="已执行">已执行</option></select>
            <input class="input" id="dg-f-kw" placeholder="搜索门店 / 城市 / 编号" />
            <button class="btn btn-sm btn-ghost" id="dg-f-reset">重置筛选</button>
            <button class="btn btn-sm" id="dg-export" title="按当前日期、范围与筛选条件导出 CSV">${ICON.download}<span>导出 CSV</span></button>
          </div>
          <div id="dg-records-table">${loadingHtml("加载诊断记录…")}</div>
        </div>
      </div>
      <div class="panel" id="dg-rules-panel" hidden>
        <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>诊断规则（可迭代）</h3><div class="panel-sub">规则 = 指标条件（当日 vs 前 4 个同星期几均值）。按运营反馈调整阈值或开关后，点击“重新扫描诊断”生效。</div></div></div>
        <div class="panel-body"><div class="rules-grid" id="dg-rules-grid">${loadingHtml("加载规则…")}</div></div>
      </div>
    </div>`;

    $("#dg-date").value = viewState.date;
    if (focus) {
      if (!task.restore) $("#dg-back").textContent = "返回看板";
      $("#dg-back").onclick = () => switchView(task.origin, {restore:task.restore});
    }
    let summary = null;
    let records = [];
    let rules = [];

    const fmtEvidenceRow = (m, t, b, c) => {
      if (m === "revenue") return { v: fmtNum(t,2), b: fmtNum(b,2), c: fmtPct(c) };
      if (m === "orders" || m === "traffic") return { v: fmtNum(t), b: fmtNum(b), c: fmtPct(c) };
      if (m === "avg_ticket") return { v: "¥" + Number(t || 0).toFixed(1), b: "¥" + Number(b || 0).toFixed(1), c: fmtPct(c) };
      if (m === "table_turnover") return { v: Number(t || 0).toFixed(2), b: Number(b || 0).toFixed(2), c: fmtPct(c) };
      if (m === "conversion_rate" || m === "waste_rate") return { v: Number(t || 0).toFixed(1) + "%", b: Number(b || 0).toFixed(1) + "%", c: m === "waste_rate" ? fmtPP(c) : fmtPct(c) };
      return { v: String(t), b: String(b), c: String(c) };
    };

    const renderStats = () => {
      const s = summary;
      const sev = s.by_severity_stores || {};
      $("#dg-stats").innerHTML = `
        <div class="mini-stat"><div class="label">命中异常门店</div><div class="value">${s.flagged_stores}<small> / ${s.scanned_stores} 家</small></div><div class="sub">记录 ${s.record_count} 条 · 待处理 ${s.pending_records} 条</div></div>
        <div class="mini-stat"><div class="label"><span class="sev-dot high"></span>高风险门店</div><div class="value" style="color:var(--red)">${sev["高"] || 0}<small> 家</small></div><div class="sub">营业额跌幅 ≥30% 或损耗率 ≥10%</div></div>
        <div class="mini-stat"><div class="label"><span class="sev-dot mid"></span>中风险门店</div><div class="value" style="color:var(--amber)">${sev["中"] || 0}<small> 家</small></div><div class="sub">规则默认严重度</div></div>
        <div class="mini-stat"><div class="label">涉及营业额</div><div class="value">${fmtMoney(s.affected_revenue)}</div><div class="sub">异常门店当日营业额合计</div></div>
        <div class="mini-stat"><div class="label">已推送企微</div><div class="value">${(State.meta.wecom.mode === "webhook" ? "实时" : "模拟")}<small> 推送</small></div><div class="sub">推送记录可在详情或排班页查看</div></div>`;
    };

    const renderCharts = () => {
      const s = summary;
      const causeEl = $("#dg-cause-chart");
      const trendEl = $("#dg-trend-chart");
      if (s.by_rule && s.by_rule.length) {
        const names = s.by_rule.map((r) => r.rule_name);
        const colors = ["#E5484D", "#F08A3C", "#7C5CF0", "#2E6BE6", "#12A594", "#EAB308"];
        initChart(causeEl, {
          backgroundColor: "transparent",
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
          grid: { left: 8, right: 40, top: 14, bottom: 8, containLabel: true },
          xAxis: { type: "value", minInterval: 1, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { lineStyle: { color: "#EEF2F7" } }, axisLine: { show: false } },
          yAxis: { type: "category", inverse: true, data: names, axisLabel: { color: "#334155", fontSize: 12 }, axisLine: { lineStyle: { color: "#E2E8F0" } }, axisTick: { show: false } },
          series: [{ type: "bar", barMaxWidth: 18, data: s.by_rule.map((r, i) => ({ value: r.count, itemStyle: { color: colors[i % colors.length], borderRadius: [0, 4, 4, 0] } })), label: { show: true, position: "right", color: "#475569", fontSize: 11 } }],
        });
      } else {
        causeEl.innerHTML = `<div class="empty-state" style="padding:40px 10px"><h4>暂无异常</h4><p>该日期范围内没有命中诊断规则的门店</p></div>`;
      }
      const trend = s.trend || [];
      initChart(trendEl, {
        backgroundColor: "transparent",
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
        grid: { left: 8, right: 16, top: 22, bottom: 8, containLabel: true },
        xAxis: { type: "category", data: trend.map((t) => t.date.slice(5)), axisLabel: { color: "#64748B", fontSize: 11 }, axisLine: { lineStyle: { color: "#E2E8F0" } }, axisTick: { show: false } },
        yAxis: { type: "value", name: "门店数", minInterval: 1, nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { lineStyle: { color: "#EEF2F7" } }, axisLine: { show: false } },
        series: [{
          type: "bar", barMaxWidth: 26, data: trend.map((t, i) => ({ value: t.stores, itemStyle: { color: i === trend.length - 1 ? "#E4572E" : "#9DB9F0", borderRadius: [4, 4, 0, 0] } })),
          label: { show: true, position: "top", color: "#64748B", fontSize: 11 },
        }],
      });
    };

    const statusTag = (st) => {
      if (st === "已执行") return `<span class="tag tag-ok">已执行</span>`;
      if (st === "已采纳") return `<span class="tag tag-ok">已采纳</span>`;
      if (st === "已忽略") return `<span class="tag tag-gray">已忽略</span>`;
      return `<span class="tag tag-orange">待处理</span>`;
    };

    const filteredRecords = () => records.filter((r) => {
      if (viewState.severity && r.severity !== viewState.severity) return false;
      if (viewState.rule && r.rule_code !== viewState.rule) return false;
      if (viewState.status && r.status !== viewState.status) return false;
      if (viewState.keyword) {
        const kw = viewState.keyword.toLowerCase();
        if (!(`${r.store_name} ${r.store_id} ${r.city} ${r.rule_name} ${r.cause_category}`.toLowerCase().includes(kw))) return false;
      }
      return true;
    });

    const renderRecords = () => {
      const list = filteredRecords();
      $("#dg-records-sub").textContent = `共 ${records.length} 条记录${list.length !== records.length ? `，筛选后 ${list.length} 条` : ""} · 点击“详情”查看证据与处置建议，可采纳/忽略/推送店长`;
      if (!list.length) {
        $("#dg-records-table").innerHTML = `<div class="table-empty">${records.length ? "没有符合筛选条件的记录" : "该日期没有异常记录，请核对数据是否已上报和扫描。"}</div>`;
        return;
      }
      const rows = list.map((r) => {
        const chg = r.changes || {};
        return `<tr>
          <td><div class="cell-strong">${escapeHtml(r.store_name)}</div><div class="small muted">${escapeHtml(r.store_id)} · ${escapeHtml(r.region)}·${escapeHtml(r.city)} · ${escapeHtml(r.store_format)}</div></td>
          <td><span class="tag tag-purple">${escapeHtml(r.rule_name)}</span><div class="small muted" style="margin-top:3px">${escapeHtml(r.cause_category)}</div></td>
          <td>${sevTag(r.severity)}</td>
          <td class="right">${fmtNum((r.target || {}).revenue,2)}</td>
          <td class="right ${chgClass(chg.revenue_chg)}">${fmtPct(chg.revenue_chg)}</td>
          <td class="right ${chgClass(chg.traffic_chg)}">${fmtPct(chg.traffic_chg)}</td>
          <td class="right ${chgClass(chg.ticket_chg)}">${fmtPct(chg.ticket_chg)}</td>
          <td class="right">${fmtPP(chg.waste_rate_diff)}</td>
          <td>${statusTag(r.status)}</td>
          <td><div class="cell-actions">
            <button class="link-btn" data-act="detail" data-id="${r.id}">详情</button>
            ${r.status !== "已执行" && r.adopted !== true ? `<button class="link-btn ok" data-act="adopt" data-id="${r.id}">采纳</button>` : ""}
            ${r.status !== "已执行" && r.adopted !== false ? `<button class="link-btn warn" data-act="ignore" data-id="${r.id}">忽略</button>` : ""}
            <button class="link-btn orange" data-act="push" data-id="${r.id}">推送</button>
          </div></td>
        </tr>`;
      }).join("");
      $("#dg-records-table").innerHTML = `<div class="table-wrap flush"><table class="data-table"><thead><tr>
        <th>门店</th><th>主因类型</th><th>严重度</th><th class="right">当日营业额</th><th class="right">营业额变化</th><th class="right">客流变化</th><th class="right">客单价变化</th><th class="right">损耗率变化</th><th>状态</th><th>操作</th>
      </tr></thead><tbody>${rows}</tbody></table></div>`;
    };

    const renderRuleOptions = () => {
      const sel = $("#dg-f-rule");
      const cur = viewState.rule;
      sel.innerHTML = `<option value="">全部主因类型</option>` + rules.map((r) => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.rule_name)}</option>`).join("");
      sel.value = cur;
    };

    const condPills = (rule) => (rule.condition.all || []).map((c) => {
      const label = METRIC_LABEL[c.metric] || c.metric;
      if (c.op === "between") return `<span class="cond-pill">${label} ∈ [${c.value[0]}, ${c.value[1]}]</span>`;
      return `<span class="cond-pill">${label} ${OP_TEXT[c.op] || c.op} ${c.value}${["waste_rate", "conversion_rate"].includes(c.metric) ? "%" : ""}</span>`;
    }).join("");

    const renderRules = () => {
      $("#dg-rule-count").textContent = rules.length;
      $("#dg-rules-grid").innerHTML = rules.map((r) => `
        <div class="rule-card ${r.enabled ? "" : "disabled"}" data-code="${escapeHtml(r.code)}">
          <div class="rule-head">
            <span class="rule-name">${escapeHtml(r.rule_name)}</span>
            ${sevTag(r.severity)}
            <span class="tag tag-gray">${escapeHtml(r.cause_category)}</span>
            <span class="small faint mono" style="margin-left:auto">${escapeHtml(r.code)}</span>
            <label class="switch" title="${r.enabled ? "点击停用" : "点击启用"}"><input type="checkbox" data-rule-toggle="${escapeHtml(r.code)}" ${r.enabled ? "checked" : ""}/><span class="slider"></span></label>
          </div>
          <div class="rule-desc">${escapeHtml(r.description)}</div>
          <div class="rule-cond">${condPills(r)}</div>
          <div class="rule-sugg">${escapeHtml(r.suggestion)}</div>
          <div class="rule-foot">
            <span class="small faint">严重度：${escapeHtml(r.severity)} · ${r.enabled ? "已启用" : "已停用"}</span>
            <button class="btn btn-sm" data-rule-edit="${escapeHtml(r.code)}">编辑阈值 / 建议</button>
          </div>
        </div>`).join("");
      $$("[data-rule-toggle]", $("#dg-rules-grid")).forEach((el) => el.addEventListener("change", async () => {
        const code = el.dataset.ruleToggle;
        try {
          await api.put(`/api/diagnosis/rules/${code}`, { enabled: el.checked });
          toast(`规则「${code}」已${el.checked ? "启用" : "停用"}，点击“重新扫描诊断”生效`, "ok");
          await loadRules();
        } catch (err) { toast(err.message, "err"); el.checked = !el.checked; }
      }));
      $$("[data-rule-edit]", $("#dg-rules-grid")).forEach((el) => el.addEventListener("click", () => openRuleEditor(el.dataset.ruleEdit)));
    };

    const openRuleEditor = (code) => {
      const rule = rules.find((r) => r.code === code);
      if (!rule) return;
      const body = `
        <div class="mb10"><span class="tag tag-purple">${escapeHtml(rule.rule_name)}</span> <span class="small muted">${escapeHtml(rule.description)}</span></div>
        <label class="form-label">条件 JSON（all 语义：全部满足才命中）</label>
        <textarea class="code-input" id="rule-cond-input" spellcheck="false">${escapeHtml(JSON.stringify(rule.condition, null, 2))}</textarea>
        <label class="form-label">处置建议</label>
        <textarea class="code-input" id="rule-sugg-input" style="min-height:100px">${escapeHtml(rule.suggestion)}</textarea>
        <div class="small muted mt12">可用指标：revenue, orders, traffic, avg_ticket, table_turnover, conversion_rate, waste_rate, revenue_chg, orders_chg, traffic_chg, ticket_chg, turnover_chg, conversion_chg, waste_rate_diff。保存后需重新扫描诊断生效。</div>`;
      const modal = openModal({
        title: `编辑诊断规则 · ${rule.rule_name}`, body, size: "modal-lg",
        footer: `<button class="btn" id="rule-edit-cancel">取消</button><button class="btn btn-primary" id="rule-edit-save">保存规则</button>`,
      });
      $("#rule-edit-cancel", modal).addEventListener("click", closeModal);
      $("#rule-edit-save", modal).addEventListener("click", async () => {
        let cond;
        try { cond = JSON.parse($("#rule-cond-input", modal).value); }
        catch (e) { toast("条件 JSON 解析失败：" + e.message, "err"); return; }
        try {
          await api.put(`/api/diagnosis/rules/${code}`, { condition: cond, suggestion: $("#rule-sugg-input", modal).value });
          closeModal();
          toast("规则已保存，点击“重新扫描诊断”后生效", "ok");
          await loadRules();
        } catch (err) { toast(err.message, "err"); }
      });
    };

    const openDetail = (id) => {
      const r = records.find((x) => x.id === id);
      if (!r) return;
      const t = r.target || {}, b = r.baseline || {}, c = r.changes || {};
      const metrics = ["revenue", "orders", "traffic", "avg_ticket", "table_turnover", "conversion_rate", "waste_rate"];
      const names = { revenue: "营业额", orders: "订单量", traffic: "客流", avg_ticket: "客单价", table_turnover: "翻台率", conversion_rate: "成交转化率", waste_rate: "损耗率" };
      const chgMap = { revenue: "revenue_chg", orders: "orders_chg", traffic: "traffic_chg", avg_ticket: "ticket_chg", table_turnover: "turnover_chg", conversion_rate: "conversion_chg", waste_rate: "waste_rate_diff" };
      const rows = metrics.map((m) => {
        const f = fmtEvidenceRow(m, t[m], b[m], c[chgMap[m]]);
        const cls = m === "waste_rate" ? (Number(c[chgMap[m]] || 0) > 0 ? "up" : "down") : chgClass(c[chgMap[m]]);
        return `<tr><td class="cell-strong">${names[m]}</td><td class="right">${f.v}</td><td class="right">${f.b}</td><td class="right ${cls}">${f.c}</td></tr>`;
      }).join("");
      const body = `
        <div class="flex between wrap gap8 mb14">
          <div><div style="font-weight:700;font-size:15px">${escapeHtml(r.store_name)} <span class="small muted">${escapeHtml(r.store_id)}</span></div>
          <div class="small muted">${escapeHtml(r.region)}·${escapeHtml(r.city)} · ${escapeHtml(r.store_format)} · ${r.biz_date}</div></div>
          <div class="flex gap8">${sevTag(r.severity)}<span class="tag tag-purple">${escapeHtml(r.rule_name)}</span>${statusTag(r.status)}</div>
        </div>
        <div class="rule-sugg mb14"><b>主因定位：</b>${escapeHtml(r.main_cause)}</div>
        <div class="table-wrap mb14"><table class="data-table"><thead><tr><th>指标</th><th class="right">当日值</th><th class="right">同星期基线</th><th class="right">变化</th></tr></thead><tbody>${rows}</tbody></table></div>
        <div class="small muted mb14">基线日期：${(r.baseline_dates || []).join("、") || "前 4 个同星期几"}</div>
        <div class="rule-sugg"><b>处置建议：</b>${escapeHtml(r.suggestion)}</div>`;
      const modal = openModal({
        title: "诊断详情与证据", body, size: "modal-lg",
        footer: `${r.status !== "已执行" && r.adopted !== true ? `<button class="btn btn-soft" id="md-adopt">采纳建议</button>` : ""}${r.status !== "已执行" && r.adopted !== false ? `<button class="btn" id="md-ignore">忽略</button>` : ""}<button class="btn" id="md-push">推送企业微信</button><button class="btn btn-primary" id="md-close">关闭</button>`,
      });
      if (["待处理","已采纳"].includes(r.status)) {
        const log = document.createElement("button");
        log.className = "btn btn-primary";
        log.textContent = "记录已执行措施";
        log.onclick = () => Followups.record({store_id:r.store_id,day:r.biz_date,kind:"diagnosis",
          subject:r.rule_code,title:r.rule_name,store:r.store_name}, () => loadAll(viewState.date));
        $(".modal-foot",modal).prepend(log);
      }
      $("#md-close", modal).addEventListener("click", closeModal);
      const adoptBtn = $("#md-adopt", modal);
      if (adoptBtn) adoptBtn.addEventListener("click", async () => { await adoptRecord(r.id, true); closeModal(); });
      const ignoreBtn = $("#md-ignore", modal);
      if (ignoreBtn) ignoreBtn.addEventListener("click", async () => { await adoptRecord(r.id, false); closeModal(); });
      $("#md-push", modal).addEventListener("click", async () => { await pushRecord(r.id); });
    };

    const adoptRecord = async (id, adopted) => {
      try {
        await api.patch(`/api/diagnosis/records/${id}`, { adopted });
        toast(adopted ? "已采纳，执行后请在工作跟进中记录措施" : "已忽略该诊断建议", "ok");
        await loadAll(viewState.date);
      } catch (err) { toast(err.message, "err"); }
    };

    const pushRecord = async (id) => {
      try {
        const res = await api.post(`/api/diagnosis/records/${id}/push`);
        const m = res.message;
        toast(`推送${m.status === "已推送" ? "成功" : m.status === "已模拟" ? "完成（模拟）" : "失败"}：${m.status}`, m.status === "失败" ? "err" : "ok");
        openModal({
          title: "企业微信推送" + (m.status === "已模拟" ? "（模拟留痕）" : ""), size: "modal-lg",
          body: `<div class="flex gap8 wrap mb14"><span class="tag ${m.status === "失败" ? "tag-high" : "tag-ok"}">${escapeHtml(m.status)}</span><span class="tag tag-gray">目标：${escapeHtml(m.target)}</span><span class="tag tag-gray">${escapeHtml(m.created_at || "")}</span></div>
            <div class="wecom-preview">${escapeHtml(m.content)}</div>
            <div class="small muted mt12">${escapeHtml(m.response_text || "")}</div>`,
          footer: `<button class="btn btn-primary" id="push-modal-close">知道了</button>`,
        });
        $("#push-modal-close").addEventListener("click", closeModal);
      } catch (err) { toast(err.message, "err"); }
    };

    const loadRules = async () => {
      rules = (await api.get("/api/diagnosis/rules")).items;
      if (!active()) return;
      renderRules();
      renderRuleOptions();
    };

    const loadAll = async (date) => {
      if (!active()) return;
      const id = ++requestId;
      if (focus) $("#dg-focus").textContent = "正在核对本店异常记录…";
      const qs = new URLSearchParams({ date });
      if (State.scope.type === "region") qs.set("region", State.scope.value);
      if (State.scope.type === "store") qs.set("store_id", State.scope.value);
      if (focus) qs.set("store_id", focus.id);
      const [s, rec] = await Promise.all([
        api.get(`/api/diagnosis/summary?${qs.toString()}`),
        api.get(`/api/diagnosis/records?${qs.toString()}`),
      ]);
      if (!active() || id !== requestId) return;
      viewState.date = date;
      summary = s;
      records = rec.items || [];
      if (focus) {
        const box = $("#dg-focus");
        const priority = {"高":3,"中":2,"低":1};
        const top = task.recordId && date === task.day ? records.find(r => r.id === task.recordId && r.store_id === focus.id && r.status === "待处理") : records.filter(r => r.store_id === focus.id)
          .sort((a,b) => priority[b.severity] - priority[a.severity])[0];
        if (top) {
          box.innerHTML = `<strong>优先排查 · ${escapeHtml(top.rule_name)}</strong>
            <span>${escapeHtml(top.suggestion || "请对照历史数据核实异常原因。")}</span>
            <button class="btn btn-sm" id="dg-evidence">查看对比数据</button>`;
          $("#dg-evidence").onclick = () => openDetail(top.id);
        } else {
          box.textContent = task.recordId && date === task.day ? "该提醒已更新，请返回首页刷新。" : "该日暂无本店异常记录，请核对数据是否已上报和扫描。";
        }
      }
      disposeCharts();
      renderStats();
      renderCharts();
      renderRecords();
    };

    // 事件绑定
    $("#dg-date").addEventListener("change", async (e) => {
      const selected = e.target.value;
      try { await loadAll(selected); } catch (err) {
        if (!active() || e.target.value !== selected) return;
        e.target.value = viewState.date;
        if (focus) $("#dg-focus").textContent = "切换日期失败，已保留原日期的数据。";
        toast(err.message, "err");
      }
    });
    ["severity", "rule", "status", "keyword"].forEach((key) => {
      const map = { severity: "#dg-f-sev", rule: "#dg-f-rule", status: "#dg-f-status", keyword: "#dg-f-kw" };
      const el = $(map[key]);
      const handler = () => { viewState[key] = el.value.trim(); renderRecords(); };
      el.addEventListener(key === "keyword" ? "input" : "change", handler);
    });
    $("#dg-f-reset").addEventListener("click", () => {
      viewState.severity = ""; viewState.rule = ""; viewState.status = ""; viewState.keyword = "";
      $("#dg-f-sev").value = ""; $("#dg-f-rule").value = ""; $("#dg-f-status").value = ""; $("#dg-f-kw").value = "";
      renderRecords();
    });
    $("#dg-export").addEventListener("click", async () => {
      const qs = new URLSearchParams({ date: viewState.date });
      if (State.scope.type === "region") qs.set("region", State.scope.value);
      if (State.scope.type === "store") qs.set("store_id", State.scope.value);
      if (focus) qs.set("store_id", focus.id);
      if (viewState.severity) qs.set("severity", viewState.severity);
      if (viewState.rule) qs.set("rule_code", viewState.rule);
      if (viewState.status) qs.set("status", viewState.status);
      if (viewState.keyword) qs.set("keyword", viewState.keyword);
      try {
        const name = await downloadFile("/api/diagnosis/records/export?" + qs.toString(), { fallback: `异常诊断_${viewState.date}.csv` });
        toast(`已导出诊断记录 CSV：${name}`, "ok");
      } catch (err) { toast(err.message, "err"); }
    });
    $("#dg-run").addEventListener("click", async () => {
      const btn = $("#dg-run");
      const original = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = `<span class="spinner"></span><span>扫描中…</span>`;
      try {
        const body = { date: viewState.date };
        if (State.scope.type === "region") body.region = State.scope.value;
        if (State.scope.type === "store") body.store_id = State.scope.value;
        if (focus) body.store_id = focus.id;
        const res = await api.post("/api/diagnosis/run", body);
        toast(`扫描完成：${res.scanned} 家门店，命中 ${res.flagged_stores} 家（高 ${res.by_severity["高"] || 0} / 中 ${res.by_severity["中"] || 0}）`, "ok", 4200);
        await loadAll(viewState.date);
      } catch (err) { toast(err.message, "err"); }
      finally { btn.disabled = false; btn.innerHTML = original; }
    });
    $("#dg-rules-toggle").addEventListener("click", () => {
      const panel = $("#dg-rules-panel");
      panel.hidden = !panel.hidden;
      if (!panel.hidden) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    $("#dg-records-table").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      if (btn.dataset.act === "detail") openDetail(id);
      else if (btn.dataset.act === "adopt") await adoptRecord(id, true);
      else if (btn.dataset.act === "ignore") await adoptRecord(id, false);
      else if (btn.dataset.act === "push") await pushRecord(id);
    });

    await Promise.all([loadRules(), loadAll(viewState.date)]);
  },
};

/* =====================================================================
 * 4. 排班备货
 * ===================================================================== */
Views.schedule = {
  async mount(root, task, active) {
    const opts = await api.get("/api/schedule/options" + scopeQuery());
    if (!active()) return;
    const win = opts.window;
    const stores = opts.stores || [];
    if (!stores.length) { root.innerHTML = `<div class="panel"><div class="empty-state"><h4>当前范围没有门店</h4></div></div>`; return; }

    const dateList = [];
    for (let d = win.min_date; d <= win.max_date; d = addDays(d, 1)) dateList.push(d);
    if (task && !stores.some(store => store.id === task.storeId)) {
      throw new Error("所选门店不在可排班范围内，请返回首页核对。");
    }
    const defaultStore = task?.storeId || stores.find((s) => s.id === State.scope.value)?.id
      || (stores.find((s) => s.id === (State.meta.demo.manager_store || {}).id) || stores[0]).id;
    const defaultDate = win.default_date;
    const viewState = { storeId: defaultStore, date: defaultDate };

    const dateLabel = (iso) => {
      const h = holidayOf(iso);
      return `${dateCN(iso)} ${weekdayCN(iso)}${h ? ` · ${h.name}` : ""}`;
    };

    root.innerHTML = `<div class="view">
      <div class="panel mb14">
        <div class="panel-body" style="padding:16px 18px">
          <div class="view-toolbar" style="margin-bottom:10px">
            <div class="toolbar-group">
              <span class="toolbar-label">门店</span>
              <select class="select" id="sc-store" style="max-width:260px">${stores.map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)}（${escapeHtml(s.id)} · ${escapeHtml(s.city)}）</option>`).join("")}</select>
              <span class="toolbar-label" style="margin-left:6px">目标日期</span>
              <select class="select" id="sc-date">${dateList.map((d) => `<option value="${d}">${dateLabel(d)}${d === defaultDate ? "（默认）" : ""}</option>`).join("")}</select>
              <button class="btn btn-primary" id="sc-generate">${ICON.refresh}<span>生成排班与备货建议</span></button>
            </div>
            <div class="date-quick" id="sc-quick">
              <button data-date="${win.min_date}">${dateCN(win.min_date)}</button>
              ${dateList.filter((d) => holidayOf(d)).slice(0, 1).map((d) => `<button data-date="${d}">${holidayOf(d).name}（${dateCN(d)}）</button>`).join("")}
            </div>
          </div>
          ${task ? '<button id="sc-back" class="btn btn-sm">返回明细</button>' : ""}
          <details class="small muted"><summary>建议怎么算？</summary>近 28 天同星期客流均值 × 近 7 日趋势系数 × 节假日系数 → 分时订单 → 三班次人手与短保食材采购建议；企业微信推送${State.meta.wecom.mode === "webhook" ? "已接入 Webhook" : "当前为模拟推送并留痕"}。</details>
        </div>
      </div>
      <div id="sc-result"></div>
      <div class="panel mt16 history-panel">
        <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>历史排班建议</h3><div class="panel-sub">点击可加载历史建议（按生成时间倒序）</div></div></div>
        <div class="panel-body" id="sc-history">${loadingHtml("加载历史记录…")}</div>
      </div>
    </div>`;

    if (task) {
      if (!task.restore) $("#sc-back").textContent = "返回看板";
      $("#sc-back").onclick = () => switchView(task.origin, {restore:task.restore});
    }
    let requestId = 0;
    $("#sc-store").value = viewState.storeId;
    $("#sc-date").value = viewState.date;

    const enrichAdvice = (adv) => {
      if (!adv) return adv;
      if (adv.max_suggested === undefined) {
        const hourly = adv.hourly || [];
        adv.max_suggested = Math.max(...hourly.map((h) => h.suggested_staff), 0);
        adv.max_current = Math.max(...hourly.map((h) => h.current_staff), 0);
        const sorted = [...hourly].sort((a, b) => b.orders - a.orders).slice(0, 2);
        adv.peaks = sorted.map((h) => ({ hour: h.hour, label: `${h.hour}:00–${h.hour + 1}:00`, orders: h.orders, need: h.need, current_staff: h.current_staff, suggested_staff: h.suggested_staff, gap: h.need - h.current_staff }));
      }
      adv.gap_shifts = adv.gap_shifts || (adv.shifts || []).filter((s) => s.gap > 0);
      return adv;
    };

    const riskTag = (level, label) => {
      const cls = level === "高" ? "tag-high" : level === "中" ? "tag-mid" : level === "低" ? "tag-low" : "tag-ok";
      return `<span class="tag ${cls}">${escapeHtml(label)}</span>`;
    };

    const renderAdvice = (adv) => {
      enrichAdvice(adv);
      const hourly = adv.hourly || [];
      const gap = Math.max(0, (adv.max_suggested || 0) - (adv.max_current || 0));
      const wraps = $("#sc-result");
      const holidayText = adv.holiday_name ? `${adv.holiday_name} · 客流系数 ×${Number(adv.holiday_factor).toFixed(2)}` : "非节假日";
      const shiftsRows = (adv.shifts || []).map((s) => `<tr>
        <td class="cell-strong">${escapeHtml(s.name)}</td>
        <td class="nowrap">${escapeHtml(s.time)}</td>
        <td class="right">${s.current}</td>
        <td class="right"><b>${s.suggested}</b></td>
        <td class="right ${s.gap > 0 ? "gap-pos" : s.gap < 0 ? "gap-neg" : ""}">${s.gap > 0 ? "+" + s.gap : s.gap}</td>
        <td class="small muted">${escapeHtml(s.note)}</td>
      </tr>`).join("");
      const ingredient = task && adv.store_id === task.storeId && adv.biz_date === defaultDate ? task.ingredient : null;
      const match = ingredient && (adv.purchase || []).find(p => p.ingredient === ingredient);
      const amount = match && Number.isFinite(match.suggested_purchase) ?
        (match.suggested_purchase > 0 ? "建议采购 "+match.suggested_purchase+" "+match.unit : "建议暂不采购") :
        "建议中没有该食材的采购量，请核对库存";
      const purchaseRows = (adv.purchase || []).map((p) => `<tr class="${p === match ? "focus-stock" : ""}">
        <td><span class="cell-strong">${escapeHtml(p.ingredient)}</span> <span class="small muted">${escapeHtml(p.category)}</span></td>
        <td class="right">${fmtNum(p.stock_qty, p.unit === "个" ? 0 : 1)} ${escapeHtml(p.unit)}</td>
        <td class="right ${p.stock_days < 0.8 ? "up" : ""}">${Number(p.stock_days).toFixed(1)} 天</td>
        <td class="right">${fmtNum(p.forecast_usage, p.unit === "个" ? 0 : 2)} ${escapeHtml(p.unit)}</td>
        <td class="right"><b>${p.suggested_purchase > 0 ? fmtNum(p.suggested_purchase, p.unit === "个" ? 0 : 1) + " " + escapeHtml(p.unit) : "—"}</b></td>
        <td>${riskTag(p.risk_level, p.risk_label)}</td>
      </tr>`).join("");
      const wecomLabel = State.meta.wecom.mode === "webhook" ? "推送企业微信" : "推送企业微信（模拟）";

      wraps.innerHTML = `
        ${ingredient ? `<section class="stock-advice" aria-live="polite">
          <strong>${escapeHtml(ingredient)} · ${escapeHtml(amount)}</strong>
          <span>${escapeHtml(adv.store_name)} · 备货日 ${escapeHtml(adv.biz_date)} · ${escapeHtml(task.day)} 库存提示：${escapeHtml(task.risk)}</span>
          <span>下单前请核实最新结存和在途采购量。</span></section>` : ""}
        <div class="panel mb14">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>${escapeHtml(adv.store_name)}｜${dateFullCN(adv.biz_date)}</h3>
            <div class="panel-sub">${escapeHtml(adv.region)} · ${escapeHtml(adv.store_format || "")} · ${holidayText} · 近 7 日趋势系数 ×${Number(adv.trend_factor).toFixed(2)} · 生成方式：${adv.model_mode === "rule" ? "规则模板" : adv.model_mode === "dify" ? "Dify 工作流" : "通义千问"}</div></div>
            <div class="flex gap8">${adv.id ? `<button class="btn btn-sm" id="sc-export">${ICON.download}<span>导出 CSV</span></button>` : ""}${adv.pushed ? `<span class="tag tag-ok">已推送 ${escapeHtml((adv.pushed_at || "").replace("T", " "))}</span>` : `<span class="tag tag-gray">未推送</span>`}</div>
          </div>
          <div class="panel-body">
            <div class="advice-kpis">
              <div class="advice-kpi"><div class="label">预测营业额</div><div class="value">${fmtAdviceMoney(adv.forecast_revenue)}</div><div class="sub">${holidayOf(adv.biz_date) ? "含节假日系数 ×" + Number(adv.holiday_factor).toFixed(2) : "平日预测"}</div></div>
              <div class="advice-kpi"><div class="label">预测客流</div><div class="value">${fmtNum(adv.forecast_traffic)}<small style="font-size:12px;font-weight:500;color:var(--muted)"> 人</small></div><div class="sub">订单 ${fmtNum(adv.forecast_orders)} 单 · 客单价 ¥${Number(adv.avg_ticket || (adv.forecast_orders ? adv.forecast_revenue / adv.forecast_orders : 0)).toFixed(1)}</div></div>
              <div class="advice-kpi"><div class="label">峰值建议在岗</div><div class="value">${adv.max_suggested}<small style="font-size:12px;font-weight:500;color:var(--muted)"> 人</small></div><div class="sub">当前排班峰值 ${adv.max_current} 人 · 高峰 ${(adv.peaks || []).map((p) => p.label).join("、")}</div></div>
              <div class="advice-kpi ${gap > 0 ? "highlight" : ""}"><div class="label">峰值人手缺口</div><div class="value">${gap > 0 ? "缺 " + gap + " 人" : "可覆盖"}</div><div class="sub">${gap > 0 ? "建议增配高峰支援并优先内部调剂" : "当前排班可覆盖高峰预估需求"}</div></div>
              <div class="advice-kpi"><div class="label">库存风险项</div><div class="value">${(adv.risks || []).length}<small style="font-size:12px;font-weight:500;color:var(--muted)"> 项</small></div><div class="sub">${(adv.risks || []).length ? (adv.risks || []).map((r) => r.ingredient).slice(0, 3).join("、") : "库存处于合理区间"}</div></div>
            </div>
            <div class="chart-box" id="sc-chart"></div>
            <div class="table-wrap mt12"><table class="data-table"><thead><tr><th>班次</th><th>时段</th><th class="right">当前</th><th class="right">建议</th><th class="right">缺口</th><th>说明</th></tr></thead><tbody>${shiftsRows}</tbody></table></div>
          </div>
        </div>
        <div class="grid g-2-1">
          <div class="panel">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>备货建议</h3><div class="panel-sub">按明日预测订单 × 单均用量 × 目标覆盖天数测算；可用 &lt;0.8 天为缺货风险，超过保质期为积压风险</div></div></div>
            <div class="panel-body"><div class="table-wrap flush"><table class="data-table"><thead><tr><th>食材 / 包材</th><th class="right">现有库存</th><th class="right">可用天数</th><th class="right">预计消耗</th><th class="right">建议采购</th><th>风险提示</th></tr></thead><tbody>${purchaseRows}</tbody></table></div></div>
          </div>
          <div class="panel">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>智能体说明与推送</h3><div class="panel-sub">由店长确认后执行</div></div></div>
            <div class="panel-body">
              <div class="summary-md">${renderMarkdown(adv.summary)}</div>
              <div class="push-box">
                <div class="flex between wrap gap8">
                  <button class="btn btn-primary" id="sc-push">${ICON.send}<span>${adv.pushed ? "再次推送" : wecomLabel}</span></button>
                  <span class="small muted">${State.meta.wecom.mode === "webhook" ? "将真实发送到企业微信群" : "未配置 Webhook，推送将模拟并留痕"}</span>
                </div>
                ${adv.pushed ? `<div class="mt12"><span class="push-status sim">已推送 · ${escapeHtml((adv.pushed_at || "").replace("T", " "))}</span></div>` : ""}
              </div>
            </div>
          </div>
        </div>`;

      // 分时图表
      initChart($("#sc-chart"), {
        backgroundColor: "transparent",
        title: { text: "分时订单与排班曲线", left: 0, top: 0, textStyle: { fontSize: 14, fontWeight: 600, color: "#0F172A" } },
        tooltip: { trigger: "axis" },
        legend: { top: 0, right: 0, icon: "roundRect", itemWidth: 12, itemHeight: 6, textStyle: { color: "#64748B", fontSize: 11 } },
        grid: { left: 8, right: 16, top: 56, bottom: 8, containLabel: true },
        xAxis: { type: "category", data: hourly.map((h) => h.label), axisLabel: { color: "#64748B", fontSize: 11 }, axisLine: { lineStyle: { color: "#E2E8F0" } }, axisTick: { show: false } },
        yAxis: [
          { type: "value", name: "订单(单)", nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { lineStyle: { color: "#EEF2F7" } }, axisLine: { show: false } },
          { type: "value", name: "人数(人)", minInterval: 1, nameTextStyle: { color: "#94A3B8", fontSize: 11 }, axisLabel: { color: "#64748B", fontSize: 11 }, splitLine: { show: false }, axisLine: { show: false } },
        ],
        series: [
          { name: "预测订单(单/时)", type: "bar", data: hourly.map((h) => h.orders), barMaxWidth: 18, itemStyle: { color: "#CBD5E1", borderRadius: [3, 3, 0, 0] } },
          { name: "需求人手(人)", type: "line", yAxisIndex: 1, smooth: true, symbol: "circle", symbolSize: 5, data: hourly.map((h) => h.need), lineStyle: { width: 2, color: "#E5484D", type: "dashed" }, itemStyle: { color: "#E5484D" } },
          { name: "当前在岗(人)", type: "line", yAxisIndex: 1, step: "middle", symbol: "none", data: hourly.map((h) => h.current_staff), lineStyle: { width: 2, color: "#12A594" }, itemStyle: { color: "#12A594" } },
          { name: "建议在岗(人)", type: "line", yAxisIndex: 1, step: "middle", symbol: "none", data: hourly.map((h) => h.suggested_staff), lineStyle: { width: 2.6, color: "#2E6BE6" }, itemStyle: { color: "#2E6BE6" } },
        ],
      });

      const exportAdvice = async () => {
        try {
          const name = await downloadFile(`/api/schedule/advice/${adv.id}/export`, { fallback: `排班备货_${adv.biz_date}.csv` });
          toast(`已导出排班与备货 CSV：${name}`, "ok");
        } catch (err) { toast(err.message, "err"); }
      };
      const expBtn = $("#sc-export");
      if (expBtn) expBtn.addEventListener("click", exportAdvice);

      $("#sc-push").addEventListener("click", async () => {
        const btn = $("#sc-push");
        btn.disabled = true;
        try {
          const res = await api.post(`/api/schedule/advice/${adv.id}/push`);
          adv.pushed = res.advice.pushed;
          adv.pushed_at = res.advice.pushed_at;
          const m = res.message;
          toast(`推送${m.status === "已推送" ? "成功" : m.status === "已模拟" ? "完成（模拟留痕）" : "失败"}`, m.status === "失败" ? "err" : "ok");
          openModal({
            title: "企业微信推送" + (m.status === "已模拟" ? "（模拟留痕）" : ""), size: "modal-lg",
            body: `<div class="flex gap8 wrap mb14"><span class="tag ${m.status === "失败" ? "tag-high" : "tag-ok"}">${escapeHtml(m.status)}</span><span class="tag tag-gray">目标：${escapeHtml(m.target)}</span><span class="tag tag-gray">${escapeHtml((m.created_at || "").replace("T", " "))}</span></div>
              <div class="wecom-preview">${escapeHtml(m.content)}</div>
              <div class="small muted mt12">${escapeHtml(m.response_text || "")}</div>`,
            footer: `<button class="btn btn-primary" id="sc-push-ok">知道了</button>`,
          });
          $("#sc-push-ok").addEventListener("click", closeModal);
          await loadHistory();
          // 更新头部状态标签（保留导出按钮并重新绑定）
          const headTags = wraps.querySelector(".panel-head .flex.gap8");
          if (headTags && adv.pushed) {
            headTags.innerHTML = `<button class="btn btn-sm" id="sc-export">${ICON.download}<span>导出 CSV</span></button><span class="tag tag-ok">已推送 ${escapeHtml((adv.pushed_at || "").replace("T", " "))}</span>`;
            const again = $("#sc-export");
            if (again) again.addEventListener("click", exportAdvice);
          }
        } catch (err) { toast(err.message, "err"); }
        finally { btn.disabled = false; }
      });
    };

    const loadHistory = async () => {
      const box = $("#sc-history");
      try {
        const qs = new URLSearchParams({ limit: "8" });
        if (State.scope.type === "region") qs.set("region", State.scope.value);
        if (State.scope.type === "store") qs.set("store_id", State.scope.value);
        const data = await api.get("/api/schedule/advices?" + qs.toString());
        const items = data.items || [];
        if (!items.length) { box.innerHTML = `<div class="table-empty">暂无历史建议，点击上方“生成排班与备货建议”开始。</div>`; return; }
        box.innerHTML = items.map((it) => `<div class="history-item" data-advice="${it.id}">
          <div class="h-main">
            <div class="h-title">${escapeHtml(it.store_name)} · ${dateFullCN(it.biz_date)}</div>
            <div class="h-sub">预测营业额 ${fmtMoney(it.forecast_revenue)} · 订单 ${fmtNum(it.forecast_orders)} 单 · ${it.has_gap ? '<span class="up">存在人手缺口</span>' : "人手可覆盖"} · 生成于 ${escapeHtml((it.created_at || "").replace("T", " "))}${it.risks && it.risks.length ? " · 风险：" + escapeHtml(it.risks.join("、")) : ""}</div>
          </div>
          ${it.pushed ? `<span class="tag tag-ok">已推送</span>` : `<span class="tag tag-gray">未推送</span>`}
        </div>`).join("");
        $$(".history-item", box).forEach((el) => el.addEventListener("click", async () => {
          try {
            if ($("#sc-generate").disabled) return;
            const id = ++requestId;
            const adv = await api.get(`/api/schedule/advice/${el.dataset.advice}`);
            if (!active() || id !== requestId) return;
            enrichAdvice(adv);
            viewState.storeId = adv.store_id;
            viewState.date = adv.biz_date;
            if ($$(`#sc-store option[value="${adv.store_id}"]`).length) $("#sc-store").value = adv.store_id;
            if ($$(`#sc-date option[value="${adv.biz_date}"]`).length) $("#sc-date").value = adv.biz_date;
            disposeCharts();
            renderAdvice(adv);
            $("#sc-result").scrollIntoView({ behavior: "smooth", block: "start" });
          } catch (err) { toast(err.message, "err"); }
        }));
      } catch (err) { box.innerHTML = `<div class="table-empty">历史记录加载失败：${escapeHtml(err.message)}</div>`; }
    };

    const generate = async () => {
      if (!active() || $("#sc-generate").disabled) return;
      const id = ++requestId;
      const storeId = $("#sc-store").value;
      const date = $("#sc-date").value;
      viewState.storeId = storeId; viewState.date = date;
      const btn = $("#sc-generate");
      disposeCharts();
      btn.disabled = true;
      btn.innerHTML = `<span class="spinner"></span><span>生成中…</span>`;
      $("#sc-result").innerHTML = `<div class="panel"><div class="loading-block"><span class="spinner dark"></span><span>正在计算客流预测、分时人手与备货建议…</span></div></div>`;
      try {
        const adv = await api.post("/api/schedule/advice", { store_id: storeId, date });
        if (!active() || id !== requestId) return;
        renderAdvice(adv);
        await loadHistory();
      } catch (err) {
        if (!active() || id !== requestId) return;
        if (!$("#sc-history .history-item")) await loadHistory();
        if (!active() || id !== requestId) return;
        $("#sc-result").innerHTML = `<div class="panel"><div class="empty-state"><h4>生成失败</h4><p>${escapeHtml(err.message)}</p></div></div>`;
        toast(err.message, "err");
      } finally {
        if (!active() || id !== requestId) return;
        btn.disabled = false;
        btn.innerHTML = `${ICON.refresh}<span>生成排班与备货建议</span>`;
      }
    };

    $("#sc-generate").addEventListener("click", generate);
    $("#sc-quick").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-date]");
      if (!btn || $("#sc-generate").disabled) return;
      $("#sc-date").value = btn.dataset.date;
      generate();
    });

    for (const field of [$("#sc-store"), $("#sc-date")]) {
      field.onchange = () => {
        ++requestId;
        disposeCharts();
        $("#sc-result").replaceChildren();
        $("#sc-generate").disabled = false;
        $("#sc-generate").textContent = "生成排班与备货建议";
      };
    }
    await generate();
  },
};

/* =====================================================================
 * 5. 经营复盘
 * ===================================================================== */
Views.review = {
  async mount(root, task, active) {
    let request = 0;
    const current = id => active() && id === request;
    const meta = State.meta;
    const viewState = {
      scopeType: State.role === "manager" ? "store" : "region",
      scopeValue: State.scope.value,
      period: "daily",
    };
    if (viewState.scopeType === "store" && !meta.stores.some((s) => s.id === viewState.scopeValue)) viewState.scopeValue = meta.demo.manager_store.id;

    root.innerHTML = `<div class="view">
      <div class="view-toolbar">
        <div class="toolbar-group">
          <span class="toolbar-label">复盘范围</span>
          <select class="select" id="rv-scope-type">
            <option value="group">全国（集团）</option>
            <option value="region">按区域</option>
            <option value="store">按门店</option>
          </select>
          <select class="select" id="rv-scope-value" style="max-width:240px"></select>
          <span class="segmented" id="rv-period">
            <button class="seg-btn active" data-period="daily">日报</button>
            <button class="seg-btn" data-period="weekly">周报</button>
          </span>
        </div>
        <div class="toolbar-group">
          <button class="btn btn-primary" id="rv-generate">${ICON.doc}<span>生成复盘报告</span></button>
        </div>
      </div>
      <div class="grid g-2-1">
        <div id="rv-doc-wrap">${loadingHtml("加载复盘报告…")}</div>
        <div class="history-panel">
          <div class="panel">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>历史复盘</h3><div class="panel-sub">点击加载历史报告（按生成时间倒序）</div></div></div>
            <div class="panel-body" id="rv-history">${loadingHtml("加载历史…")}</div>
          </div>
        </div>
      </div>
    </div>`;

    const renderScopeValue = () => {
      const sel = $("#rv-scope-value");
      if (viewState.scopeType === "group") { sel.hidden = true; return; }
      sel.hidden = false;
      if (viewState.scopeType === "region") {
        sel.innerHTML = meta.regions.map((r) => `<option value="${escapeHtml(r.name)}">${escapeHtml(r.name)}区域（${r.count} 家）</option>`).join("");
        if (!meta.regions.some((r) => r.name === viewState.scopeValue)) viewState.scopeValue = meta.demo.ops_region;
      } else {
        const groups = {};
        meta.stores.forEach((s) => { (groups[s.region] = groups[s.region] || []).push(s); });
        sel.innerHTML = Object.entries(groups).map(([region, stores]) => `<optgroup label="${escapeHtml(region)}">${stores.map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)}（${escapeHtml(s.id)}）</option>`).join("")}</optgroup>`).join("");
        if (!meta.stores.some((s) => s.id === viewState.scopeValue)) viewState.scopeValue = meta.stores[0].id;
      }
      sel.value = viewState.scopeValue;
    };

    const selection = () => ({
      scope_type: viewState.scopeType,
      scope_value: viewState.scopeType === "group" ? "" : viewState.scopeValue,
      period_type: viewState.period
    });
    const matches = report => Object.entries(selection()).every(([k,v]) => report[k] === v);
    const renderReport = (report) => {
      if (!matches(report)) throw new Error("报告范围或周期已变化，请重新选择");
      const st = report.stats || {};
      const chg = st.changes || {};
      const target = st.target || {};
      const anomaly = st.anomaly || {};
      const wrap = $("#rv-doc-wrap");
      wrap.innerHTML = `<div class="report-doc">
        <div class="report-top">
          <div class="r-title">${ICON.doc} ${escapeHtml(report.title)} <span class="tag tag-gray">${report.model_mode === "rule" ? "规则模板" : report.model_mode === "dify" ? "Dify 工作流" : "通义千问"}</span></div>
          <div class="flex gap8">
            <button class="btn btn-sm" id="rv-copy">${ICON.copy}<span>复制报告</span></button>
            <button class="btn btn-sm" id="rv-download">${ICON.download}<span>下载报告</span></button>
            <button class="btn btn-sm" id="rv-print">打印 / 导出 PDF</button>
          </div>
        </div>
        <div class="report-doc-body">
          <div class="report-stats">
            <div class="report-stat"><div class="label">${st.period_type === "weekly" ? "近7天" : "当日"}营业额</div><div class="value">${target.revenue == null ? "—" : "¥"+fmtNum(target.revenue,2)}</div><div class="small ${chgClass(chg.revenue_chg)}">${fmtPct(chg.revenue_chg)}（较${st.period_type === "weekly" ? "前7天" : "同期均值"}）</div></div>
            <div class="report-stat"><div class="label">覆盖门店</div><div class="value">${st.store_count || "—"}${st.scope_count > st.store_count ? "/"+st.scope_count : ""}<small style="font-size:12px;font-weight:500;color:var(--muted)"> 家</small></div><div class="small muted">${escapeHtml(st.start)}${st.start === st.end ? "" : " 至 "+escapeHtml(st.end)}</div></div>
            <div class="report-stat"><div class="label">异常门店 / 高风险</div><div class="value">${anomaly.flagged_stores || 0}<small style="font-size:12px;font-weight:500;color:var(--red)"> / ${anomaly.high_stores || 0}</small></div><div class="small muted">诊断记录 ${anomaly.records || 0} 条</div></div>
            <div class="report-stat"><div class="label">排班建议推送</div><div class="value">${st.pushed_count || 0}<small style="font-size:12px;font-weight:500;color:var(--muted)"> / ${st.advice_count || 0}</small></div><div class="small muted">已推送 / 已生成</div></div>
          </div>
          <div class="report-md">${renderMarkdown(report.content_md)}</div>
        </div>
      </div>`;
      $("#rv-copy").addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(report.content_md); toast("已复制报告 全文", "ok"); }
        catch (e) { toast("复制失败，请手动复制", "warn"); }
      });
      $("#rv-download").addEventListener("click", async () => {
        try {
          const name = await downloadFile(`/api/review/reports/${report.id}/export`, { fallback: `经营复盘_${report.title}.md` });
          toast(`已下载报告：${name}`, "ok");
        } catch (err) { toast(err.message, "err"); }
      });
      $("#rv-print").addEventListener("click", () => window.print());
    };

    const emptyDoc = () => {
      $("#rv-doc-wrap").innerHTML = `<div class="panel"><div class="empty-state">
        <div class="icon">${ICON.doc}</div><h4>还没有复盘报告</h4>
        <p>生成报告后可查看销售、异常门店和行动建议。</p>
        <p style="margin-top:14px"><button class="btn btn-primary" id="rv-empty-gen">生成报告</button></p>
      </div></div>`;
      const b = $("#rv-empty-gen");
      if (b) b.addEventListener("click", generate);
    };

    const showHistory = async (reportId, scroll) => {
      const id = ++request;
      try {
        const report = await api.get("/api/review/reports/"+reportId);
        if (!current(id)) return;
        renderReport(report);
        if (scroll) $("#rv-doc-wrap").scrollIntoView({block:"start"});
      } catch (err) {
        if (current(id)) {emptyDoc();toast(err.message,"err");}
      }
    };

    const loadHistory = async (autoLoad = false) => {
      const id = ++request;
      const box = $("#rv-history");
      try {
        const data = await api.get("/api/review/reports?"+new URLSearchParams({...selection(),limit:12}));
        if (!current(id)) return;
        const items = (data.items || []).filter(matches);
        if (!items.length) { box.innerHTML = `<div class="table-empty">暂无历史报告</div>`; if (autoLoad) emptyDoc(); return; }
        box.innerHTML = items.map((it, idx) => `<div class="history-item" data-report="${it.id}">
          <div class="h-main"><div class="h-title">${escapeHtml(it.title)}</div><div class="h-sub">${escapeHtml((it.created_at || "").replace("T", " "))} · ${it.model_mode === "rule" ? "规则模板" : it.model_mode === "dify" ? "Dify" : "通义千问"} · 异常门店 ${(it.stats || {}).anomaly ? it.stats.anomaly.flagged_stores : 0} 家</div></div>
          <span class="tag ${it.period_type === "weekly" ? "tag-teal" : "tag-low"}">${it.period_type === "weekly" ? "周报" : "日报"}</span>
          ${idx === 0 ? `<span class="tag tag-orange">最新</span>` : ""}
        </div>`).join("");
        $$(".history-item", box).forEach(el => el.onclick = () => showHistory(el.dataset.report,true));
        if (autoLoad) await showHistory(items[0].id,false);
      } catch (err) {
        if (!current(id)) return;
        box.textContent = "历史加载失败："+err.message;
        if (autoLoad) emptyDoc();
      }
    };

    const buttonLabel = () => {
      const button=$("#rv-generate");
      button.disabled=false;
      button.innerHTML=ICON.doc+"<span>"+(viewState.period==="daily"?"生成日报":"生成周报")+"</span>";
    };
    const reload = () => {
      buttonLabel();
      $("#rv-doc-wrap").innerHTML = loadingHtml("正在查找对应报告…");
      $("#rv-history").innerHTML = loadingHtml("加载历史…");
      loadHistory(true);
    };
    const generate = async () => {
      const id = ++request;
      $("#rv-history").innerHTML = loadingHtml("生成后更新历史…");
      const btn = $("#rv-generate");
      btn.disabled = true;
      btn.innerHTML = `<span class="spinner"></span><span>生成中…</span>`;
      $("#rv-doc-wrap").innerHTML = `<div class="panel"><div class="loading-block"><span class="spinner dark"></span><span>正在汇总经营指标、异常诊断与行动建议…</span></div></div>`;
      try {
        const report = await api.post("/api/review/generate", selection());
        if (!current(id)) return;
        renderReport(report);
        $("#rv-doc-wrap .r-title").insertAdjacentHTML("beforeend", ' <span class="tag tag-ok" role="status">已保存</span>');
      } catch (err) {
        if (!current(id)) return;
        emptyDoc();
        toast(err.message, "err");
      }
      buttonLabel();
      loadHistory(false);
    };

    $("#rv-scope-type").value = viewState.scopeType;
    renderScopeValue();
    if (limitedAccount) $("#rv-scope-type").disabled = $("#rv-scope-value").disabled = true;
    $("#rv-scope-type").addEventListener("change", (e) => {
      viewState.scopeType = e.target.value;
      if (viewState.scopeType === "region") viewState.scopeValue = State.scope.type === "region" ? State.scope.value : meta.demo.ops_region;
      if (viewState.scopeType === "store") viewState.scopeValue = State.scope.type === "store" ? State.scope.value : meta.demo.manager_store.id;
      renderScopeValue();
      reload();
    });
    $("#rv-scope-value").addEventListener("change", (e) => { viewState.scopeValue = e.target.value; reload(); });
    $$("#rv-period .seg-btn").forEach((b) => b.addEventListener("click", () => {
      if (viewState.period === b.dataset.period) return;
      viewState.period = b.dataset.period;
      reload();
      $$("#rv-period .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
    }));
    $("#rv-generate").addEventListener("click", generate);

    reload();
  },
};
