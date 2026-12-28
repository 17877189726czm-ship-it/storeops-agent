"use strict";

const missChoices = ["日期错误","门店范围错误","指标理解错误","数据结果不符","服务异常","其他"];

function assessmentHtml(r,idx) {
  if (r?.mode !== "chatflow" || !r.assessable || r.advice) return "";
  const button = (key,label) => `<button class="chip" data-assess="${key}" data-idx="${idx}"
    aria-pressed="${r.assessment===key}" ${r.assessment===key?"disabled":""}>${label}</button>`;
  return `<div class="qa-assess"><span>问数核对 · 仅查数时填写</span>
    ${r.fallback?"":button("hit","命中")} ${button("miss","未命中")}
    ${r.assessment?button("clear","撤销标记"):""}
    ${r.assessment==="miss" ? `<div class="qi-reasons" role="group" aria-label="未命中原因">
      <span>未命中原因（选填）</span>
      ${missChoices.map(label=>`<button class="chip" data-idx="${idx}" data-assess="miss"
        data-reason="${label}" aria-pressed="${r.missReason===label}">${label}</button>`).join("")}
      ${r.missReason ? `<button class="chip" data-idx="${idx}" data-assess="miss">清除原因</button>` : ""}
    </div>` : ""}</div>`;
}

async function saveAssessment(btn) {
  const i = Number(btn.dataset.idx);
  const msg = State.qaThread[i], r = msg?.res || msg?.failedReply;
  if (!r || r.saving) return;
  const box = btn.closest(".qa-assess");
  r.saving = true;
  try {
    const result = await api.post("/api/workflows/chatflow/"+r.log_id+"/assessment",
      {session_id:r.session_id,result:btn.dataset.assess,reason:btn.dataset.reason});
    r.assessment = result.result;
    r.missReason = result.reason;
    if (box.isConnected) box.outerHTML = assessmentHtml(r,i);
    toast(r.assessment ? "已更新问数核对结果" : "已撤销问数标记","ok");
  } catch(err) { toast(err.message,"err"); }
  finally { r.saving = false; }
}

const retestLabels = {pending:"待复测", passed:"复测通过", failed:"仍未解决"};
function retestSummary(counts) {
  return Object.entries(retestLabels).map(([key,label])=>label+" "+counts[key]).join(" · ");
}

function retestTable(rows) {
  if (!rows?.length) return "";
  const pct = n => n == null ? "—" : n+"%";
  const count = (row,i,key) => row[key] ? `<button type="button" data-drill="${i}" data-kind="${key}"
    aria-label="${escapeHtml(row.reason)}，${retestLabels[key]} ${row[key]} 条">${row[key]}</button>` : "0";
  return `<h4>复测效果</h4>
    <div class="qi-scroll qi-matrix"><table><thead><tr><th>原因</th><th>未命中</th><th>待复测</th><th>通过</th><th>仍未解决</th><th>覆盖率</th><th>通过率</th></tr></thead>
    <tbody>${rows.map((r,i)=>`<tr><th>${escapeHtml(r.reason)}</th><td>${r.total}</td>
      <td>${count(r,i,"pending")}</td><td>${count(r,i,"passed")}</td><td>${count(r,i,"failed")}</td>
      <td>${pct(r.coverage_pct)}</td><td>${pct(r.pass_pct)}</td></tr>`).join("")}</tbody></table></div>
    <p class="small muted">覆盖率 = 已复测 ÷ 未命中，通过率 = 通过 ÷ 已复测。按原回复日期统计，点击蓝色数字查看明细。</p>`;
}

function insightBody(data) {
  const t = data.total, esc = escapeHtml;
  const pct = value => value == null ? "—" : value+"%";
  const seconds = value => value == null ? "—" : (value/1000).toFixed(2)+" 秒";
  const costs = Object.entries(t.costs || {}).map(([currency, item]) =>
    esc(`${item.amount} ${currency}（${item.samples} 条）`)).join("、");
  const card = (title,value,detail) => `<div><span>${title}</span><b>${value}</b><small>${detail}</small></div>`;
  const peak = Math.max(1,...data.daily.map(d=>d.replies));
  const reasons = Object.entries(t.reasons || {}).filter(([,n])=>n>0).sort((a,b)=>b[1]-a[1]);
  return `<p class="small muted">${esc(data.store)} · ${esc(data.start)} 至 ${esc(data.end)} · 仅当前账号</p>
    <div class="qi-cards">
    ${card("云端回复",t.replies,"服务异常回复 "+t.fallbacks+" 条")}
    ${card("问数命中率",pct(t.hit_pct),t.hit+" 命中 / "+(t.hit+t.miss)+" 已核对")}
    ${card("建议采纳率",pct(t.adoption_pct),t.adopt+" 采纳 / "+(t.adopt+t.decline)+" 已处理")}
    ${card("回答好评率",pct(t.positive_pct),t.up+" 好评 / "+(t.up+t.down)+" 已评价")}</div>
    <p class="qi-time">平均响应 ${seconds(t.avg_ms)}　P50 响应 ${seconds(t.p50_ms)}　P95 响应 ${seconds(t.p95_ms)}</p>
    <p class="small muted">云端上报 · Token ${t.tokens == null ? "暂无数据" : Number(t.tokens).toLocaleString("zh-CN")+"（"+Number(t.token_samples)+"/"+t.replies+" 条）"}　费用 ${costs || "暂无数据"}</p>
    ${data.slowest?.length ? `<details>
      <summary>查看耗时最长的 ${data.slowest.length} 条回复</summary>
      <p class="small muted">按云端调用耗时降序排列，时间为服务器记录时间。${t.replies < 20 ? "不足 20 条时，P95 等于最大值。" : ""}仅包含已保存的回复。</p>
      <div class="qi-scroll"><table><thead><tr><th>记录时间</th><th>耗时</th><th>对话</th><th>服务异常回复</th><th>Token</th></tr></thead>
      <tbody>${data.slowest.map(r=>`<tr><th scope="row">${esc(r.at)}</th><td>${seconds(r.ms)}</td>
        <td>${r.continued == null ? "—" : r.continued ? "追问" : "新对话"}</td>
        <td>${r.fallback ? "是" : "否"}</td><td>${r.tokens == null ? "—" : Number(r.tokens).toLocaleString("zh-CN")}</td></tr>`).join("")}</tbody></table></div>
    </details>` : ""}
    ${!t.replies ? "<p>该时段暂无云端回复。可切换时间范围或先完成一次问数。</p>" : ""}
    <div data-retest-table>${retestTable(data.retest_rows)}</div>
    <h4>未命中原因 · ${t.miss} 条</h4>
    ${reasons.length ? `<div class="qi-breakdown">${reasons.map(([label,n])=>
      `<div><span>${esc(label)}</span><meter min="0" max="${t.miss}" value="${n}"></meter><b>${n} 条</b></div>`).join("")}</div>
      <small>按人工标记统计，服务异常回复数由系统单独统计。</small>
      <details class="qi-review"><summary>复查未命中问题</summary>
        <p data-retest-summary>${data.retests ? retestSummary(data.retests) : ""}</p>
        <select class="select" aria-label="筛选未命中原因"><option value="">全部原因</option>
        ${reasons.map(([label,n])=>`<option value="${esc(label)}">${esc(label)}（${n}）</option>`).join("")}</select>
        <select class="select" data-status aria-label="筛选复测状态"><option value="">全部复测状态</option>
        ${Object.entries(retestLabels).map(([key,label])=>`<option value="${key}">${label}</option>`).join("")}</select>
        <p>仅当前账号和本店。请在核对新回答后手动记录复测结果，原问数命中率保持不变。</p>
        <div aria-live="polite" data-misses></div>
      </details>` : "<p>该时段暂无未命中记录。</p>"}
    <h4>建议处理</h4><div class="qi-scroll"><table><thead><tr><th>业务</th><th>采纳</th><th>不采纳</th><th>待处理</th><th>采纳率</th></tr></thead><tbody>
    ${data.kinds.map(k=>`<tr><th>${esc(k.kind)}</th><td>${k.adopt}</td><td>${k.decline}</td><td>${k.pending}</td><td>${pct(k.adoption_pct)}</td></tr>`).join("")}
    </tbody></table></div>
    <h4>每日回复量</h4><div class="qi-scroll"><table><thead><tr><th>日期</th><th>回复数</th><th>异常</th><th>命中率</th><th>采纳率</th></tr></thead><tbody>
    ${data.daily.slice().reverse().map(d=>`<tr><th>${esc(d.day)}</th><td><meter min="0" max="${peak}" value="${d.replies}"></meter> ${d.replies}</td><td>${d.fallbacks}</td><td>${pct(d.hit_pct)}</td><td>${pct(d.adoption_pct)}</td></tr>`).join("")}
    </tbody></table></div>
    <details><summary>统计口径</summary><p>按服务器记录回复的自然日统计，包含今天。仅统计已落库的云端回复。异常指已识别的服务异常文案，未返回回复的超时和权限拦截不计入。</p>
    <p>命中率仅反映手动核对样本，点赞单独统计。建议取最新决定，撤销计为待处理。没有有效样本时显示 —。P95 为按耗时从小到大排列后第 95 百分位的云端调用耗时。</p></details>`;
}

function missPage(data, hasPrevious) {
  const esc = escapeHtml;
  return data.items.map((item,i)=>`<article>
    <small>${esc(item.time)} · ${esc(item.reason)}${item.resolved_day ?
      " · 当时补全日期 "+esc(item.resolved_day) : ""}</small>
    <strong>${esc(item.query)}</strong>
    <p>回复摘要 · ${esc(item.excerpt)}</p>
    ${item.dated_query ? `<p>按原日期复测 · ${esc(item.dated_query)}</p>
      <button type="button" class="chip" data-fill="${i}" data-dated>按原日期填入</button>` : ""}
    <button type="button" class="chip" data-fill="${i}">填入原问题</button>
    <div class="qi-draft-warning" hidden><span role="alert"></span>
      <button type="button" class="chip" data-return>返回草稿</button></div>
    <div class="qi-retest"><span>${retestLabels[item.retest] || "待复测"}${item.retested_at ? " · "+esc(item.retested_at) : ""}</span>
      ${Object.entries(retestLabels).filter(([key])=>key!==(item.retest||"pending")).map(([key,label])=>
        `<button type="button" class="chip" data-record="${i}" data-result="${key}">${key==="pending"?"撤销复测":label}</button>`).join("")}
    </div>
  </article>`).join("") + (data.items.length ? "" : "<p>暂无符合条件的问题。</p>") +
  (hasPrevious ? '<button class="chip" data-prev>上一页</button>' : "") +
  (data.before ? '<button class="chip" data-next>下一页</button>' : "");
}

function fillMissDraft(input, query, warning) {
  if (!input || input.isConnected === false) return toast("请重新打开经营问数","warn");
  if (input.value.length) {
    const message = "请先处理当前草稿。已保留输入框内容，未填入原问题。";
    if (!warning) return toast(message,"warn");
    warning.hidden = false;
    warning.querySelector("span").textContent = message;
    warning.querySelector("[data-return]").onclick = ()=>{
      closeModal();
      input.focus();
    };
    warning.scrollIntoView({block:"nearest"});
    return;
  }
  if (State.qaBusy) return toast("请等待当前问答完成","warn");
  closeModal();
  input.value = query;
  input.dispatchEvent(new Event("input"));
  input.focus();
}

function bindMissReview(out, days, input, rows) {
  const panel = out.querySelector(".qi-review");
  if (!panel) return;
  const filter = panel.querySelector("select"), list = panel.querySelector("[data-misses]");
  const status = panel.querySelector("[data-status]");
  const matrix = out.querySelector("[data-retest-table]");
  matrix.onclick = e=>{
    const btn = e.target.closest("[data-drill]");
    if (!btn) return;
    const index = Number(btn.dataset.drill);
    filter.value = index ? rows[index].reason : "";
    status.value = btn.dataset.kind;
    if (panel.open) loadPage([]);
    else panel.open = true;
    panel.scrollIntoView({block:"nearest"});
  };
  let version = 0;
  async function loadPage(stack) {
    const current = ++version;
    const params = new URLSearchParams({days});
    if (filter.value) params.set("reason",filter.value);
    if (status.value) params.set("status",status.value);
    if (stack.length) params.set("before",stack[stack.length-1]);
    list.textContent = "正在读取…";
    try {
      const data = await api.get("/api/workflows/chatflow/insights/misses?"+params);
      if (current !== version || !list.isConnected) return;
      list.innerHTML = missPage(data,stack.length>0);
      list.querySelectorAll("[data-fill]").forEach(btn=>{
        const item = data.items[Number(btn.dataset.fill)];
        btn.onclick = ()=>fillMissDraft(input,btn.hasAttribute("data-dated") ? item.dated_query : item.query,
          btn.closest("article").querySelector(".qi-draft-warning"));
      });
      list.querySelectorAll("[data-record]").forEach(btn=>{
        btn.onclick = async ()=>{
          const item = data.items[Number(btn.dataset.record)];
          const buttons = list.querySelectorAll("button");
          buttons.forEach(b=>b.disabled=true);
          try {
            await api.post("/api/workflows/chatflow/"+item.log_id+"/retest",{status:btn.dataset.result});
            toast("复测状态已更新","ok");
            if (!list.isConnected) return;
            const stats = await api.get("/api/workflows/chatflow/insights?days="+days);
            rows = stats.retest_rows;
            matrix.innerHTML = retestTable(rows);
            panel.querySelector("[data-retest-summary]").textContent = retestSummary(stats.retests);
            if (current===version) await loadPage(status.value ? [] : stack);
          } catch(err) { toast(err.message,"err"); }
          finally { buttons.forEach(b=>b.disabled=false); }
        };
      });
      if (data.before) list.querySelector("[data-next]").onclick = ()=>loadPage([...stack,data.before]);
      if (stack.length) list.querySelector("[data-prev]").onclick = ()=>loadPage(stack.slice(0,-1));
    } catch(err) { if (current===version) list.textContent = err.message; }
  }
  status.onchange = filter.onchange = ()=>loadPage([]);
  panel.ontoggle = ()=>{
    if (panel.open) loadPage([]);
    else { version++; list.textContent = ""; }
  };
}

function showInsights(input) {
  const modal = openModal({title:"智能体使用效果",size:"modal-lg",body:`
    <div class="qi-toolbar"><select class="select" aria-label="统计范围"><option value="1">今天</option><option value="7" selected>近 7 天</option><option value="30">近 30 天</option></select>
    <button class="chip" data-refresh>刷新</button><button class="chip" data-csv disabled>导出 CSV</button>
    <button class="chip" data-retest-csv disabled>导出复测 CSV</button></div>
    <div class="qi-body" aria-live="polite"></div>`});
  const out = modal.querySelector(".qi-body"), select = modal.querySelector("select");
  const csv = modal.querySelector("[data-csv]");
  const retestCsv = modal.querySelector("[data-retest-csv]");
  const url = "/api/workflows/chatflow/insights";
  let request = 0;
  async function refresh() {
    const run = ++request;
    csv.disabled = retestCsv.disabled = true;
    out.textContent = "正在汇总…";
    try {
      const data = await api.get(url+"?days="+select.value);
      if (request !== run || !out.isConnected) return;
      out.innerHTML = insightBody(data);
      bindMissReview(out, select.value, input, data.retest_rows);
      csv.disabled = retestCsv.disabled = false;
    } catch(err) { if (request===run) out.textContent = err.message; }
  }
  retestCsv.onclick = async () => {
    try { await downloadFile(url+".csv?report=retests&days="+select.value,{fallback:"复测效果.csv"}); }
    catch(err) { toast(err.message,"err"); }
  };
  csv.onclick = async () => {
    try { await downloadFile(url+".csv?days="+select.value,{fallback:"使用效果.csv"}); }
    catch(err) { toast(err.message,"err"); }
  };
  select.onchange = modal.querySelector("[data-refresh]").onclick = refresh;
  refresh();
}
