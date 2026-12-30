"use strict";

const LiveBoard = (() => {
  const esc = escapeHtml;
  const money = n => n == null ? "暂无" : "¥" + n.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
  const risk = {low:"缺货风险",over:"积压风险",unknown:"消耗不足以估算",ok:"正常"};
  const clock = t => t ? t.slice(11,16) : "—";
  const mode = t => !t.enabled ? "本地数据 · 未接入" : t.demo ? "模拟同步" : "接口同步";
  let current, refresh, version = 0;

  function stampText(value,day) {
    if (!value) return "未记录时分";
    return value.slice(0,10)===day ? clock(value) : value.slice(0,16).replace("T"," ");
  }

  function timeLines(p,t) {
    const lines=[p.day ? "数据日期 "+p.day : "暂无数据"];
    if (p.day) {
      const first=stampText(p.oldest,p.day);
      const last=stampText(p.newest,p.day);
      const range=first===last ? last : first+" 至 "+stampText(p.newest,p.oldest?.slice(0,10));
      lines.push((t.enabled?"更新时间 ":"本地更新 ")+range+(p.newest && p.time_incomplete?"（部分）":""));
    }
    if (t.enabled) {
      const state={failed:"同步失败",partial:"部分失败",running:"同步中"}[p.status];
      if (state || p.stale) lines.push([state,p.stale && "数据可能过期"].filter(Boolean).join(" · "));
      lines.push(p.running ? "每 "+p.minutes+" 分钟 · 下次 "+stampText(p.next_at,t.now.slice(0,10)) : "未开启定时同步");
    }
    return lines;
  }

  const timeText = (p,t) => timeLines(p,t).join(" · ");
  const timeHtml = (p,t) => timeLines(p,t).map(line=>esc(line)).join("<br>");

  function note() {
    if (!current || !current.timing.enabled) return "";
    const t = current.timing;
    return mode(t)+" · 看板快照（查询日期以回答为准）　POS "+timeText(t.sources.pos,t)+"　库存 "+timeText(t.sources.inventory,t);
  }

  function taskLabel(task, manager) {
    const store = manager ? "" : task.store+" · ";
    const when = task.day ? task.day.slice(5)+" · " : "";
    switch(task.kind) {
      case "check_stock": return ["先核对库存", "库存缺失、过期或上报不完整", "查库存"];
      case "check_sales": return ["先核对销售", "销售缺失、过期或上报不完整", "查销售"];
      case "unknown": return ["核对食材用量", when+"日耗数据不足，无法估算可用天数", "查明细"];
      case "diagnosis": return [store+task.rule, when+task.severity+"风险 · 诊断待处理", "查原因"];
      case "low": return [store+task.ingredient+" 可能缺货",
        when+(task.days===0?"已无结存":task.days<0.01?"预计不足 0.01 天":"预计可用 "+task.days.toFixed(2)+" 天")+"，核对在途量", "看备货"];
      case "over": return [store+task.ingredient+" 可能积压",
        when+"预计可用 "+task.days.toFixed(2)+" 天，保质期 "+task.shelf_life+" 天", "查用量"];
    }
  }

  function attention(d, manager, low, over) {
    const tasks=d.priorities || [];
    const alerts=[];
    const cards=tasks.map((task,i)=>{
      const [title,reason,action]=taskLabel(task,manager);
      return `<button class="priority-row" data-priority="${i}">
        <span><strong>${esc(title)}</strong><small>${esc(reason)}</small></span>
        <b>${action} →</b></button>`;
    }).join("");
    for (const [key,n,label] of [["low",low,"可能缺货"],["over",over,"可能积压"]]) {
      if (n>0 && !tasks.some(t=>t.kind==="check_stock")) alerts.push(`<button data-live="${key}">${n}${manager?" 种食材":" 家店"}${label} →</button>`);
    }
    if (!cards && !alerts.length) return "";
    return `<section class="priority-panel" aria-label="优先关注">
      <div class="attention"><b>优先关注</b>${alerts.join("")}</div>${cards}</section>`;
  }

  function render(el,d) {
    const t=d.timing, {pos,inventory}=t.sources;
    const manager=State.role==="manager";
    const low=manager?d.low:d.low_stores, over=manager?d.over:d.over_stores;
    const top=d.items[0];
    const warning = p => p.stale || ["partial","failed"].includes(p.status) ? "late":"";
    const scope = p => p.covered < d.stores ? " · 已报 "+p.covered+"/"+d.stores+" 店" : "";
    el.innerHTML=`<div class="live-title"><b>${mode(t)}</b><span>${esc(scopeLabel())} · ${d.stores} 家店</span>
      <button id="follow-open">工作跟进</button><button data-live="reload" title="重新读取看板数据">刷新</button></div>
      <div class="live-pair">
      <button data-live="sales" class="live-cell ${warning(pos)}"><span>${pos.day===t.now.slice(0,10)?"今日":"最近营业日"}营业额${scope(pos)}　↗</span>
      <strong>${money(d.revenue)}</strong><span>${d.orders==null?"暂无订单数据":d.orders+" 笔订单"} · ${manager?"查看销售明细":"查看门店排行"}</span>
      <small class="live-time">${timeHtml(pos,t)}</small></button>
      <button data-live="stock" class="live-cell ${warning(inventory)}"><span>${manager?"食材库存":"区域库存"}${scope(inventory)}　↗</span>
      <strong>${!d.stock?"暂无库存":manager?esc(top.name)+" "+top.qty+" "+esc(top.unit):"已报 "+inventory.covered+" / "+d.stores+" 家店"}</strong>
      <span>${manager && d.stock?(top.days==null?"日耗未知":"最先用完")+" · 查库存":d.stock+" 条库存记录 · 查看明细"}</span>
      <small class="live-time">${timeHtml(inventory,t)}</small></button></div>${attention(d,manager,low,over)}`;
  }

  async function details(stock, initialRisk="", initialSearch="") {
    const token=version, query=scopeQuery();
    try {
      const target=$("#live-board");
      const d=await api.get("/api/live"+query+(query?"&":"?")+"detail=true");
      if (!target?.isConnected) return;
      if(token!==version || query!==scopeQuery() || !$("#live-board")) return;
      const t=d.timing, p=stock?t.sources.inventory:t.sources.pos;
      const search=$("#live-search")?.value ?? initialSearch;
      const selected=initialRisk || $("#risk-filter")?.value || "";
      const table = (heads,rows) => `<div class="live-list"><table class="data-table"><thead><tr>${heads.map(h=>"<th>"+h+"</th>").join("")}</tr></thead>
        <tbody>${rows.map(row=>"<tr>"+row.map((v,i)=>`<td data-label="${heads[i]}">${esc(String(v))}</td>`).join("")+"</tr>").join("")}</tbody></table></div>`;
      openModal({title:scopeLabel()+" · "+(stock?"库存明细":"销售明细"),size:"wide",body:`
        <p class="muted">${mode(t)} · ${esc(timeText(p,t))} · 覆盖 ${p.covered}/${d.stores} 店</p>
        <div class="live-filters"><button class="btn btn-sm" id="reload-detail">刷新明细</button>${stock?`<select class="select" id="risk-filter" aria-label="风险筛选"><option value="">全部库存</option><option value="low">缺货风险</option><option value="over">积压风险</option><option value="ok">正常</option><option value="unknown">消耗数据不足</option></select>`:""}
        <input id="live-search" class="input" aria-label="搜索明细" placeholder="${stock?"搜索食材或门店":"搜索门店名称或编号"}"></div>
        <div id="live-results"></div>
        ${stock?'<p class="live-note">可用天数 = 结存 ÷ 日均用量。少于 0.8 天提示缺货风险，超过保质期提示积压风险。同一家店可能同时有两类风险。</p>':""}
        ${!stock && d.hours.length?'<h4>所选范围分时销售 · '+p.day+'</h4>'+table(["时段","实收","订单"],d.hours.map(h=>[h.hour+":00",money(h.revenue),h.orders])):""}
        <p class="live-note" id="live-count" aria-live="polite"></p>`});
      const filter=()=>{
        const q=$("#live-search").value.trim().toLowerCase(), key=$("#risk-filter")?.value;
        const matches=(stock?d.items:d.sales).filter(r=>(!key || key===r.risk) && [r.store,r.id,r.name].join(" ").toLowerCase().includes(q));
        const heads=stock?["门店","食材","结存","日均用量","可用天数","风险","库存日","更新时间"]:["门店","营业额","订单","客流","更新时间"];
        const rows=matches.map(r=>stock?[r.store+" "+r.id,r.name,r.qty+" "+r.unit,r.daily_usage>0?r.daily_usage+" "+r.unit:"待核对",r.days==null?"—":r.days.toFixed(2),risk[r.risk],r.day,stampText(r.updated_at,r.day)]:[r.store+" "+r.id,money(r.revenue),r.orders,r.traffic,stampText(r.updated_at,p.day)]);
        const results=$("#live-results");
        results.innerHTML=rows.length?table([...heads,"操作"],rows.map(row=>[...row,""])):"<p>没有匹配的记录，请调整筛选条件。</p>";
        $("#live-count").textContent="共 "+matches.length+" 条记录";
        results.querySelectorAll("tbody tr").forEach((row,i)=>{
          const item=matches[i], button=document.createElement("button");
          button.className="btn btn-soft btn-sm store-task";
          button.textContent=stock?"看备货建议":"查这家店";
          button.setAttribute("aria-label",button.textContent+" · "+item.store+(stock?" · "+item.name:""));
          button.onclick=()=>{
            if (token!==version || query!==scopeQuery() || !target.isConnected) return closeModal();
            const searchText=$("#live-search").value;
            closeModal();
            switchView(stock?"schedule":"diagnosis",{
              storeId:item.id, day:stock?item.day:p.day, ingredient:stock?item.name:null,
              risk:stock?risk[item.risk]:null, origin:State.view,
              restore:{stock,filter:key,search:searchText}
            });
          };
          row.lastElementChild.append(button);
        });
      };
      $("#reload-detail").onclick=()=>details(stock);
      $("#live-search").value=search;
      if(stock) $("#risk-filter").value=selected;
      $("#live-search").oninput=filter;
      if(stock) $("#risk-filter").onchange=filter;
      filter();

    } catch(e) {toast(e.message,"err");}
  }

  function start(restore) {
    const el=$("#live-board"), token=++version, query=scopeQuery();
    if (!el) return;
    current=null;
    let busy=false, previous;
    el.textContent="正在读取销售和库存…";
    refresh=async ()=>{
      if(busy || token!==version || !el.isConnected || document.hidden) return;
      busy=true;
      try {
        const d=await api.get("/api/live"+query);
        if(token!==version || !el.isConnected || query!==scopeQuery()) return;
        const {pos,inventory}=d.timing.sources;
        const signature=JSON.stringify([d.priorities,pos.oldest,pos.newest,inventory.oldest,inventory.newest,d.revenue,d.orders,d.low,d.over,pos.status,inventory.status]);
        if(previous && previous!==signature && State.view==="overview" && !$("#ov-sched-run:disabled")){
          mountCurrentView();return;
        }
        previous=signature;
        current=d;
        render(el,d);
        if(pos.day && State.meta.data_end<pos.day){State.meta.data_end=pos.day;renderSidebarStatus();}
      } catch(e) {
        if(token===version){current=null;el.innerHTML='<span>暂时读取不到销售和库存</span> <button class="btn" data-live="reload">重试</button>';}
      } finally {busy=false;}
    };
    el.onclick=e=>{
      if(e.target.closest("#follow-open")) return Followups.open(()=>refresh());
      const choice=e.target.closest("[data-priority]");
      if (choice) {
        const task=current?.priorities[Number(choice.dataset.priority)];
        if (!task || token!==version || query!==scopeQuery()) return;
        if (task.kind==="check_sales") return details(false);
        if (task.kind==="check_stock") return details(true);
        if (task.kind==="unknown") return details(true,"unknown");
        if (task.kind==="over") return details(true,"over",task.store_id+" "+task.ingredient);
        return switchView(task.kind==="low"?"schedule":"diagnosis",{
          storeId:task.store_id, day:task.day, recordId:task.record_id,
          ingredient:task.ingredient, risk:risk[task.kind], origin:State.view
        });
      }
      const op=e.target.closest("[data-live]")?.dataset.live;
      if(op==="reload") refresh();
      else if(op) details(op!=="sales", ["low","over"].includes(op)?op:"");
    };
    refresh();
    if (restore) details(restore.stock, restore.filter, restore.search);
  }
  setInterval(()=>refresh?.(),30000);
  document.addEventListener("visibilitychange",()=>refresh?.());
  return {start,note};
})();
