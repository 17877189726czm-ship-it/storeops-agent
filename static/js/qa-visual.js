"use strict";

// 每条回答只保存选择状态，ECharts 实例沿用页面统一的销毁与缩放机制。
function qaPlot(v, index, trend) {
  const m = v.metrics[index];
  const labels = trend ? v.dates : [v.reference, "本期"];
  const data = trend ? m.values : [m.baseline, m.value];
  return {
    animation: false, aria: { enabled: true },
    grid: { top: 32, left: 6, right: 18, bottom: 8, containLabel: true },
    tooltip: { trigger: "axis", renderMode: "richText", confine: true },
    xAxis: { type: "category", data: labels, boundaryGap: !trend,
      axisTick: {show:false}, axisLine:{lineStyle:{color:"#d7ddea"}},
      axisLabel: { color:"#475569", hideOverlap:true, formatter: s => trend ? s.slice(5) : s } },
    yAxis: { type:"value", name:m.unit, scale:trend, splitNumber:4,
      splitLine:{lineStyle:{color:"#eef2f7"}}, axisLabel:{color:"#64748b"} },
    series: [{ name:m.label + " (" + m.unit + ")", type:trend ? "line" : "bar", data,
      barMaxWidth:70, symbol:"circle", symbolSize:8, showAllSymbol:true, connectNulls:false,
      itemStyle:{ color: p => !trend && p.dataIndex === 0 ? "#a7bad6" : "#245dc4",
        borderRadius: [5,5,0,0] },
      lineStyle:{color:"#245dc4",width:2.5},
      areaStyle:trend ? {color:"#eaf1ff"} : undefined,
      label:{show:!trend,position:"top",color:"#334155"} }]
  };
}

function mountQaVisual(el, msg) {
  if (!el) return;
  const {visual:v, table} = msg.res;
  const state = msg.plot || (msg.plot = {index:0, trend:v.trend, day:v.dates.length-1, open:false});
  const esc = escapeHtml;
  const tone = m => {
    if (!m.delta) return "";
    return (m.key === "waste_rate" ? m.delta > 0 : m.delta < 0) ? "watch" : "gain";
  };
  el.innerHTML = `<div class="qv-header"><strong>${esc(v.store)} · ${esc(v.period)}</strong><span>本地演示库 · 指标联动</span></div>
    <div class="qv-cards">${v.metrics.slice(0,4).map((m,i) =>
      `<button type="button" data-metric="${i}"><span>${esc(m.label)}</span><b>${esc(table.rows[i].value)}</b>
      <small class="${tone(m)}">${esc(table.rows[i].change)}</small></button>`).join("")}</div>
    <div class="qv-controls"><select aria-label="查看指标">${v.metrics.map((m,i) =>
      `<option value="${i}">${esc(m.label)}</option>`).join("")}</select>
      <div><button type="button" data-view="compare">基准对比</button>
      <button type="button" data-view="trend">${v.dates.length} 天走势</button></div></div>
    <div class="qv-chart" role="img"></div>
    <div class="qv-point"></div>
    <details ${state.open ? "open" : ""}><summary>全部指标 · ${esc(v.reference)}对比（点击任意行切换图表）</summary>
    <div class="msg-table"><table><thead><tr>${table.columns.map(c=>`<th>${esc(c.label)}</th>`).join("")}</tr></thead>
    <tbody>${table.rows.map((r,i)=>`<tr data-row="${i}"><td><button type="button" data-metric="${i}">${esc(r.metric)}</button></td>
      <td>${esc(r.value)}</td><td>${esc(r.baseline)}</td><td class="${tone(v.metrics[i])}">${esc(r.change)}</td></tr>`).join("")}</tbody></table></div></details>`;
  const find = s => el.querySelector(s);
  const select = find("select"), canvas = find(".qv-chart"), point = find(".qv-point");
  const details = find("details");
  details.ontoggle = () => { state.open = details.open; };
  let chart;
  function showPoint() {
    const m = v.metrics[state.index], row = table.rows[state.index];
    const day = v.dates[state.day], value = m.values[state.day];
    // 追问范围固定取这条回复的图表区间，不受点选日期或其他轮次影响。
    const first = v.dates[0], last = v.dates[v.dates.length-1];
    const rangeAsk = v.period === last && v.dates.length === 7
      ? `<button type="button" data-ask="${esc(`查询${v.store}从${first}至${last}的${m.label}趋势`)}">追问 ${esc(first)} 至 ${esc(last)} 的${esc(m.label)}趋势 →</button>`
      : "";
    if (!state.trend) {
      point.innerHTML = `<span>${esc(v.reference)} ${esc(row.baseline)} → 本期 ${esc(row.value)} · <b class="${tone(m)}">${esc(row.change)}</b></span>
        <button type="button" data-view="trend">查看每日明细 →</button>${rangeAsk}`;
      return;
    }
    const summary = value == null ? "暂无数据" : value.toLocaleString("zh-CN",{maximumFractionDigits:2}) + m.unit;
    point.innerHTML = `<select aria-label="选择营业日">${v.dates.map((d,i)=>
      `<option value="${i}" ${state.day===i?"selected":""}>${esc(d)}</option>`).join("")}</select>
      <strong aria-live="polite">${esc(m.label)} ${esc(summary)}</strong>
      <button type="button" data-ask="${esc("诊断"+v.store+"在"+day+"的营业额异常")}" ${value==null?"disabled":""}>诊断该日营业额 →</button>${rangeAsk}`;
    point.querySelector("select").onchange = e => {
      state.day = Number(e.target.value);
      showPoint();
      point.querySelector("select").focus({preventScroll:true});
    };
  }
  function draw() {
    const m = v.metrics[state.index];
    if (m.baseline == null) state.trend = true;
    select.value = String(state.index);
    el.querySelectorAll("[data-row]").forEach(row=>row.classList.toggle("selected",+row.dataset.row===state.index));
    el.querySelectorAll("[data-metric]").forEach(b=>b.setAttribute("aria-pressed",String(+b.dataset.metric===state.index)));
    find('[data-view="compare"]').disabled = m.baseline == null;
    el.querySelectorAll(".qv-controls [data-view]").forEach(b=>b.setAttribute("aria-pressed",String((b.dataset.view==="trend")===state.trend)));
    canvas.setAttribute("aria-label",m.label+(state.trend?"每日走势，点击数据点查看当日值":"基准对比，点击柱形查看走势"));
    const option = qaPlot(v,state.index,state.trend);
    if (chart) chart.setOption(option,true);
    else {
      chart = initChart(canvas,option);
      if (!chart) {
        canvas.textContent = "图表暂不可用，请查看指标明细。";
        canvas.style.height = "auto";
        details.open = true;
      } else chart.on("click",p=>{
        if (p.componentType!=="series") return;
        if (state.trend) { state.day=p.dataIndex; showPoint(); }
        else { state.trend=true; draw(); }
      });
    }
    showPoint();
  }
  select.onchange = () => { state.index=Number(select.value); draw(); };
  el.onclick = e => {
    const control = e.target.closest("[data-metric],[data-row],[data-view]");
    if (!control || !el.contains(control)) return;
    const {metric,row,view} = control.dataset;
    if (view != null) state.trend=view==="trend";
    else state.index=Number(metric ?? row);
    draw();
    if (control.closest("tbody")) canvas.scrollIntoView({block:"nearest"});
  };
  draw();
}
