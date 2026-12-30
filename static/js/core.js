/* ================= 门店经营智能体 · 核心脚本（API、状态、路由、通用组件） ================= */
"use strict";

let loginToken = "";
let limitedAccount = false;

async function signIn() {
  if (!(await api.get("/api/auth/status")).enabled) return null;
  const dialog = document.createElement("dialog");
  dialog.style.cssText = "margin:auto;border:0;border-radius:18px;padding:30px;width:min(390px,92vw);color:var(--text)";
  dialog.innerHTML = '<form style="display:grid;gap:16px"><h2>门店经营智能体</h2>' +
    '<label>账号<input class="input" style="width:100%;margin-top:6px" name="username" autocomplete="username" required autofocus></label>' +
    '<label>密码<input class="input" style="width:100%;margin-top:6px" type="password" name="password" autocomplete="current-password" required></label>' +
    '<div role="alert" style="color:var(--red)"></div><button class="btn btn-primary">登录</button></form>';
  document.body.appendChild(dialog);
  dialog.oncancel = e => e.preventDefault();
  dialog.showModal();
  return new Promise(resolve => {
    dialog.querySelector("form").onsubmit = async e => {
      e.preventDefault();
      const btn = dialog.querySelector("button");
      btn.disabled = true;
      try {
        const login = await api.post("/api/auth/login", Object.fromEntries(new FormData(e.target)));
        loginToken = login.access_token;
        const user = await api.get("/api/auth/me");
        limitedAccount = user.role !== "admin";
        dialog.close();
        dialog.remove();
        resolve(user);
      } catch (error) {
        dialog.querySelector("[role=alert]").textContent = error.message;
        btn.disabled = false;
      }
    };
  });
}

async function readQaStream(resp, onPreview) {
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.error) throw new Error(event.error);
        if (typeof event.preview === "string") onPreview(event.preview);
        if (typeof event.delta === "string") onPreview(null, event.delta);
        if (event.result?.log_id) return event.result;
      }
    }
    throw new Error("解读中断，请稍后重新查询。");
  } finally {
    reader.releaseLock();
  }
}

const api = {
  async request(path, { method = "GET", body, onPreview } = {}) {
    const opts = { method, headers: loginToken ? {Authorization: "Bearer " + loginToken} : {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    if (onPreview && typeof TextDecoderStream !== "undefined") opts.headers.Accept = "application/x-ndjson";
    const cloud = method === "POST" && path === "/api/workflows/chatflow";
    if (cloud) opts.signal = AbortSignal.timeout(State.chatflowWaitMs || 70000);
    let resp, data;
    try {
      resp = await fetch(path, opts);
      const ct = resp.headers.get("content-type") || "";
      if (resp.ok && onPreview && ct.includes("application/x-ndjson")) {
        return readQaStream(resp, onPreview);
      }
      if (ct.includes("application/json")) {
        data = await resp.json().catch(() => null);
      } else {
        data = await resp.text().catch(() => "");
      }
      if (cloud && (opts.signal.aborted || (resp.ok && typeof data?.answer_md !== "string"))) {
        throw new Error("云端回复不完整");
      }
    } catch (e) {
      if (cloud) {
        const reason = opts.signal.aborted ? "等待回复超时" : "未收到完整回复";
        throw new Error(reason + "，云端可能仍在处理。请先核对结果，避免重复提交。");
      }
      throw new Error("网络请求失败，请确认后端服务已启动（python main.py）");
    }
    if (resp.status === 401 && loginToken) location.reload();
    if (!resp.ok) {
      let msg = "请求失败（HTTP " + resp.status + "）";
      if (data && data.detail) {
        msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
      throw Object.assign(new Error(msg), {status:resp.status,
        safeRetry:cloud && resp.headers.get("X-Chatflow-Recovery") === "retry"});
    }
    return data;
  },
  get(path) { return this.request(path); },
  post(path, body, onPreview) { return this.request(path, { method: "POST", body: body ?? {}, onPreview }); },
  put(path, body) { return this.request(path, { method: "PUT", body }); },
  patch(path, body) { return this.request(path, { method: "PATCH", body }); },
};

function filenameFromDisposition(header, fallback) {
  const cd = header || "";
  const star = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (star) {
    try { return decodeURIComponent(star[1].trim().replace(/^"|"$/g, "")); } catch (e) { /* ignore */ }
  }
  const plain = cd.match(/filename="?([^";]+)"?/i);
  return plain ? plain[1].trim() : fallback;
}

/** 下载附件（GET / POST JSON）：服务端返回附件时自动取 Content-Disposition 中的中文文件名。 */
async function downloadFile(path, { method = "GET", body, fallback = "export" } = {}) {
  const opts = { method, headers: loginToken ? {Authorization: "Bearer " + loginToken} : {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let resp;
  try { resp = await fetch(path, opts); }
  catch (e) { throw new Error("网络请求失败，请确认后端服务已启动（python main.py）"); }
  if (!resp.ok) {
    let msg = "导出失败（HTTP " + resp.status + "）";
    try {
      const data = await resp.json();
      if (data && data.detail) msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  const blob = await resp.blob();
  const name = filenameFromDisposition(resp.headers.get("content-disposition"), fallback);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  return name;
}

const State = {
  meta: null,
  view: "overview",
  role: "ops", // ops 区域运营 | manager 店长
  scope: { type: "region", value: "" },
  charts: [],
  qaThread: [],      // 问数对话记录（跨视图保留）
  qaSessionId: null,
  qaBusy: false,
  currentView: null, // 当前视图实例（用于局部刷新）
};

const VIEWS_META = {
  sync: { title: "数据接入中心", sub: "上游连接 · 数据补同步 · 任务日志" },
  overview: { title: "经营总览", sub: "查看销售、客流和同期变化" },
  qa: { title: "经营助手", sub: "" },
  diagnosis: { title: "异常诊断", sub: "查看哪些门店下滑，排查客流和客单价变化" },
  schedule: { title: "排班备货", sub: "按时段查看需要多少人、食材要补多少" },
  review: { title: "经营复盘", sub: "一键生成集团 / 区域 / 门店日报与周报，行动建议可追踪" },
  knowledge: { title: "知识库", sub: "指标口径、诊断规则、巡店标准、营销规范与排班备货指引" },
};

/* ---------- DOM 与格式化工具 ---------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function debounce(fn, wait = 150) {
  let timer = null;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), wait); };
}

function parseDate(iso) { return new Date(iso + "T00:00:00"); }
function weekdayCN(iso) {
  const names = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  return names[parseDate(iso).getDay()];
}
function dateCN(iso) {
  const d = parseDate(iso);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}
function dateFullCN(iso) {
  const d = parseDate(iso);
  return `${d.getMonth() + 1}月${d.getDate()}日 ${weekdayCN(iso)}`;
}
function addDays(iso, n) {
  const d = parseDate(iso);
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function fmtNum(v, digits = 0) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtMoney(v) {
  if (v === null || v === undefined) return "—";
  if (Math.abs(v) >= 100000) return "¥" + (v / 10000).toFixed(1) + "万";
  return "¥" + fmtNum(v, 0);
}
function fmtPct(v, digits = 1) {
  if (v === null || v === undefined) return "—";
  return (v > 0 ? "+" : "") + Number(v).toFixed(digits) + "%";
}
function fmtPP(v) {
  if (v === null || v === undefined) return "—";
  return (v > 0 ? "+" : "") + Number(v).toFixed(1) + "pp";
}
function chgClass(v) {
  if (v === null || v === undefined || Math.abs(v) < 0.05) return "flat";
  return v > 0 ? "up" : "down";
}
function chgArrow(v) {
  if (v === null || v === undefined || Math.abs(v) < 0.05) return "→";
  return v > 0 ? "▲" : "▼";
}

function toast(message, type = "info", duration = 3200) {
  const wrap = $("#toast-wrap");
  const node = document.createElement("div");
  node.className = `toast ${type}`;
  node.textContent = message;
  wrap.appendChild(node);
  setTimeout(() => { node.style.opacity = "0"; node.style.transition = "opacity .25s"; setTimeout(() => node.remove(), 260); }, duration);
}

/* ---------- 弹窗 ---------- */
function openModal({ title = "", body = "", footer = "", size = "" }) {
  const backdrop = $("#modal-backdrop");
  const modal = $("#modal");
  modal.className = `modal ${size}`;
  modal.innerHTML = `
    <div class="modal-head"><h3>${escapeHtml(title)}</h3><button class="close-btn" id="modal-close-btn" aria-label="关闭">×</button></div>
    <div class="modal-body">${body}</div>
    ${footer ? `<div class="modal-foot">${footer}</div>` : ""}`;
  backdrop.hidden = false;
  $("#modal-close-btn").addEventListener("click", closeModal);
  return modal;
}
function closeModal() {
  $("#modal-backdrop").hidden = true;
  $("#modal").innerHTML = "";
}

/* ---------- 简易 Markdown 渲染（先转义再渲染，防 XSS） ---------- */
function inlineMd(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}
function renderMarkdown(md) {
  if (!md) return "";
  const lines = String(md).replace(/\r\n/g, "\n").split("\n");
  let html = "";
  let i = 0;
  let listType = null;
  const closeList = () => { if (listType) { html += `</${listType}>`; listType = null; } };
  const cellClass = (cell, header) => {
    const isChg = /变化|缺口/.test(header || "");
    if (!isChg) return "";
    const s = cell.trim();
    if (s.startsWith("+")) return " class=\"up num\"";
    if (s.startsWith("-")) return " class=\"down num\"";
    return "";
  };
  while (i < lines.length) {
    const line = lines[i];
    // 表格
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      closeList();
      const parseRow = (row) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
      const header = parseRow(line);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { bodyRows.push(parseRow(lines[i])); i++; }
      html += `<div class="table-wrap"><table class="data-table"><thead><tr>${header.map((h) => `<th>${inlineMd(h)}</th>`).join("")}</tr></thead><tbody>${bodyRows
        .map((r) => `<tr>${r.map((c, idx) => `<td${cellClass(c, header[idx])}>${inlineMd(c)}</td>`).join("")}</tr>`)
        .join("")}</tbody></table></div>`;
      continue;
    }
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      closeList();
      const level = Math.min(m[1].length + 1, 4);
      html += `<h${level}>${inlineMd(m[2])}</h${level}>`;
      i++; continue;
    }
    if (/^\s*---+\s*$/.test(line)) { closeList(); html += "<hr>"; i++; continue; }
    if ((m = line.match(/^>\s?(.*)$/))) { closeList(); html += `<blockquote>${inlineMd(m[1])}</blockquote>`; i++; continue; }
    if ((m = line.match(/^\s*[-*]\s+(.*)$/))) {
      if (listType !== "ul") { closeList(); html += "<ul>"; listType = "ul"; }
      html += `<li>${inlineMd(m[1])}</li>`; i++; continue;
    }
    if ((m = line.match(/^\s*\d+[.、]\s+(.*)$/))) {
      if (listType !== "ol") { closeList(); html += "<ol>"; listType = "ol"; }
      html += `<li>${inlineMd(m[1])}</li>`; i++; continue;
    }
    if (!line.trim()) { closeList(); i++; continue; }
    closeList(); html += `<p>${inlineMd(line)}</p>`; i++;
  }
  closeList();
  return html;
}

/* ---------- 图表实例管理 ---------- */
function initChart(dom, option) {
  if (!dom || !window.echarts || !option) return null;
  let inst;
  try {
    inst = window.echarts.init(dom, null, { renderer: "canvas" });
    inst.setOption(option, true);
    State.charts.push(inst);
    return inst;
  } catch (e) {
    if (inst) inst.dispose();
    console.warn("chart init failed", e);
    return null;
  }
}
function disposeCharts() {
  State.charts.forEach((c) => { try { c.dispose(); } catch (e) { /* ignore */ } });
  State.charts = [];
}

/* ---------- 表格渲染（问数结果） ---------- */
function renderDataTable(table) {
  if (!table || !table.columns || !table.rows) return "";
  const cols = table.columns;
  const head = cols.map((c) => `<th>${escapeHtml(c.label)}</th>`).join("");
  const body = table.rows.map((row) => `<tr>${cols.map((c) => {
    const raw = row[c.key];
    const text = raw === undefined || raw === null || raw === "" ? "—" : String(raw);
    const isChg = c.key.endsWith("_chg") || c.key.endsWith("_diff") || c.label.includes("变化") || c.label.includes("缺口");
    let cls = "";
    if (isChg) {
      if (text.startsWith("+")) cls = "up";
      else if (text.startsWith("-")) cls = "down";
      else cls = "flat";
    }
    let content = escapeHtml(text);
    if (c.key === "severity") content = sevTag(text);
    if (c.key === "diagnosis" && text !== "—") {
      const sev = text.includes("高") ? "高" : text.includes("中") ? "中" : "低";
      content = `<span class="tag ${sev === "高" ? "tag-high" : sev === "中" ? "tag-mid" : "tag-low"}">${escapeHtml(text)}</span>`;
    }
    if (["store", "metric", "name", "date"].includes(c.key) && !isChg) content = `<span class="cell-strong">${content}</span>`;
    const align = (isChg || c.key === "gap") ? " class=\"right ${cls}\"" : (cls ? ` class="${cls}"` : "");
    return `<td${align}>${content}</td>`;
  }).join("")}</tr>`).join("");
  return `<div class="table-wrap flush"><table class="data-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function sevTag(sev) {
  const cls = sev === "高" ? "tag-high" : sev === "中" ? "tag-mid" : "tag-low";
  return `<span class="tag ${cls}">${escapeHtml(sev)}</span>`;
}

function loadingHtml(text = "加载中…") {
  return `<div class="loading-block"><span class="spinner dark"></span><span>${escapeHtml(text)}</span></div>`;
}

function errorState(root, err, retryFn) {
  root.innerHTML = `<div class="panel"><div class="empty-state">
    <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M12 8v4M12 16h.01"/></svg></div>
    <h4>页面加载失败</h4><p>${escapeHtml(err.message || err)}</p>
    <p style="margin-top:14px"><button class="btn btn-primary" id="retry-btn">重新加载</button></p>
  </div></div>`;
  const btn = $("#retry-btn", root);
  if (btn && retryFn) btn.addEventListener("click", retryFn);
}

/* ---------- 外壳：导航、角色、范围 ---------- */
function renderSidebarStatus() {
  const m = State.meta;
  const llmLabel = m.llm.mode === "rule" ? "规则兜底" : (m.llm.mode === "dify" ? "Dify 工作流" : "通义千问");
  const llmDot = m.llm.mode === "rule" ? "warn" : "ok";
  const dataLabel = m.data_backend === "mysql" ? "MySQL 8" : "SQLite（演示）";
  const dataDot = m.data_backend === "mysql" ? "ok" : "warn";
  const cacheLabel = m.cache.backend === "redis" ? "Redis" : "内存 TTL 缓存";
  const wecomLabel = m.wecom.notice_mode === "live" ? "本店 Webhook" :
    m.wecom.mode === "webhook" ? "Webhook 已配置" : "模拟推送留痕";
  $("#sidebar-status").innerHTML = `
    <div class="status-title">运行状态</div>
    <div class="status-item"><span class="dot ${dataDot}"></span><span class="k">数据层</span><span class="v">${dataLabel}</span></div>
    <div class="status-item"><span class="dot ok"></span><span class="k">缓存</span><span class="v">${cacheLabel}</span></div>
    <div class="status-item"><span class="dot ${llmDot}"></span><span class="k">大模型</span><span class="v">${llmLabel}</span></div>
    <div class="status-item"><span class="dot ${wecomLabel.includes("Webhook") ? "ok" : "warn"}"></span><span class="k">企业微信</span><span class="v">${wecomLabel}</span></div>`;
  const chip = $("#data-date-chip");
  chip.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4M16 3v4M3 10h18"/></svg>数据截至 ${m.data_end}（${weekdayCN(m.data_end)}）`;
}

function renderScopeSelect() {
  const m = State.meta;
  const sel = $("#scope-select");
  if (State.role === "ops") {
    sel.innerHTML = m.regions.map((r) => `<option value="${escapeHtml(r.name)}">${escapeHtml(r.name)}区域（${r.count} 家）</option>`).join("");
    if (!m.regions.some((r) => r.name === State.scope.value)) State.scope = { type: "region", value: m.demo.ops_region };
  } else {
    const groups = {};
    m.stores.forEach((s) => { (groups[s.region] = groups[s.region] || []).push(s); });
    sel.innerHTML = Object.entries(groups).map(([region, stores]) =>
      `<optgroup label="${escapeHtml(region)}">${stores.map((s) => `<option value="${escapeHtml(s.id)}">${escapeHtml(s.name)}（${escapeHtml(s.id)}）</option>`).join("")}</optgroup>`
    ).join("");
    if (!m.stores.some((s) => s.id === State.scope.value)) State.scope = { type: "store", value: m.demo.manager_store.id };
  }
  sel.value = State.scope.value;
  updateRoleButtons();
}

function updateRoleButtons() {
  const manager = State.role === "manager";
  const nav = $(".nav"), more = $("#more-work");
  const item = name => nav.querySelector('[data-view="' + name + '"]');
  const primary = manager ? "schedule" : "diagnosis";
  const secondary = manager ? "diagnosis" : "schedule";
  nav.insertBefore(item(primary), more);
  more.insertBefore(item(secondary), item("knowledge"));
  nav.insertBefore(item("review"), more);
  item("overview").querySelector(".nav-text").textContent = manager ? "本店经营" : "区域经营";
  item("diagnosis").querySelector(".nav-text").textContent = manager ? "查找异常" : "异常门店";
  more.open = more.contains(item(State.view));
  $$(".role-btn").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.role === State.role)));
  if (State.view === "qa") $("#page-title").textContent = manager ? "店长助手" : "区域经营助手";
  $$(".role-btn").forEach((b) => b.classList.toggle("active", b.dataset.role === State.role));
}

function onScopeOrRoleChange(remount = true) {
  State.qaThread = [];
  State.qaDraft = "";
  State.qaSessionId = "web-" + Math.random().toString(36).slice(2, 10);
  $("#turns").replaceChildren();
  renderScopeSelect();
  if (State.view === "qa") {
    if (State.currentView && State.currentView.refreshScopeHint) State.currentView.refreshScopeHint();
  } else if (remount) {
    mountCurrentView();
  }
}

function setMenu(open) {
  document.body.classList.toggle("menu-open", open);
  $("#shade").hidden = !open;
  $("#menu").setAttribute("aria-expanded", String(open));
  $(".main").inert = open;
  if (open) $(".close-menu").focus();
}
function bindShell() {
  $("#menu").onclick = () => setMenu(true);
  $("#shade").onclick = $(".close-menu").onclick = () => setMenu(false);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && document.body.classList.contains("menu-open")) setMenu(false);
  });
  window.matchMedia("(max-width: 900px)").addEventListener("change", () => setMenu(false));
  $("#new-chat").onclick = () => {
    if (!State.meta || State.qaBusy) return;
    setMenu(false);
    if (State.view !== "qa") switchView("qa");
    queueMicrotask(() => { $("#qa-reset")?.click(); $("#qa-input")?.focus(); });
  };
  $$(".nav-item").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $$(".role-btn").forEach((btn) => btn.addEventListener("click", () => {
    const role = btn.dataset.role;
    if (role === State.role) return;
    State.role = role;
    State.scope = { ...State.meta.role_scopes[role] };
    if (role === "ops" && !State.scope.value) State.scope = { type: "region", value: State.meta.demo.ops_region };
    onScopeOrRoleChange(true);
  }));
  $("#scope-select").addEventListener("change", (e) => {
    State.scope = { type: State.role === "manager" ? "store" : "region", value: e.target.value };
    onScopeOrRoleChange(true);
  });
  const backdrop = $("#modal-backdrop");
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) closeModal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !backdrop.hidden) closeModal(); });
}

let mountNumber = 0;
function mountCurrentView(task = null) {
  const number = ++mountNumber;
  const active = () => number === mountNumber;
  const root = $("#view-root");
  disposeCharts();
  State.currentView = null;
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === State.view));
  document.body.classList.toggle("is-chat", State.view === "qa");
  $("#recent").hidden = true;
  const meta = VIEWS_META[State.view];
  $("#page-title").textContent = meta.title;
  updateRoleButtons();
  if (State.view === "sync") $("#maintenance").open = true;
  $("#page-sub").textContent = meta.sub;
  document.title = `${meta.title} · 门店经营智能体`;
  const view = Views[State.view];
  if (!view) { root.innerHTML = `<div class="empty-state">未知视图</div>`; return; }
  root.innerHTML = `<div class="view">${loadingHtml("正在加载" + meta.title + "…")}</div>`;
  Promise.resolve()
    .then(() => active() && view.mount(root, task, active))
    .then((instance) => { if (active()) State.currentView = instance || null; })
    .catch((err) => {
      if (!active()) return;
      console.error(err);
      const node = $("#view-root .view") || root;
      errorState(node, err, () => mountCurrentView(task));
    });
}

function switchView(name, task = null) {
  setMenu(false);
  if (limitedAccount && name === "sync") name = "overview";
  if (!VIEWS_META[name]) return;
  State.view = name;
  try { history.replaceState(null, "", "#" + name); } catch (e) { /* ignore */ }
  mountCurrentView(task);
  window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
}

/* ---------- 启动 ---------- */
async function initApp() {
  bindShell();
  try {
    const user = await signIn();
    State.meta = await api.get("/api/meta");
    if (user) {
      const logout = document.createElement("button");
      logout.className = "btn btn-sm";
      logout.textContent = user.username + " · 退出";
      logout.onclick = async () => {
        try { await api.post("/api/auth/logout"); }
        finally { location.reload(); }
      };
      $(".topbar-right").appendChild(logout);
    }
    if (limitedAccount) {
      const cloudStatus = await api.get("/api/workflows/chatflow").catch(() => ({}));
      State.chatflow = cloudStatus.available === true;
      State.chatflowWaitMs = cloudStatus.wait_ms;
      State.role = user.role;
      State.scope = user.scope;
      document.body.classList.add("restricted");
      $$(".role-btn, #scope-select").forEach(b => b.disabled = true);
    }
  } catch (err) {
    document.body.innerHTML = `<div style="display:flex;height:100vh;align-items:center;justify-content:center;padding:24px">
      <div class="panel" style="max-width:520px"><div class="empty-state">
      <h4>无法连接后端服务</h4><p>${escapeHtml(err.message)}</p>
      <p style="margin-top:10px">请在项目目录执行 <code>python main.py</code> 启动服务后刷新页面。</p>
      </div></div></div>`;
    return;
  }
  if (!limitedAccount) State.scope = { ...State.meta.role_scopes.ops };
  if (!State.scope.value) State.scope = { type: "region", value: State.meta.demo.ops_region };
  State.qaSessionId = "web-" + Math.random().toString(36).slice(2, 10);
  renderSidebarStatus();
  renderScopeSelect();
  window.addEventListener("resize", debounce(() => {
    State.charts.forEach((c) => { try { c.resize(); } catch (e) { /* ignore */ } });
  }, 160));
  const hash = (location.hash || "#qa").slice(1);
  switchView(VIEWS_META[hash] ? hash : "overview");
}

document.addEventListener("DOMContentLoaded", initApp);
