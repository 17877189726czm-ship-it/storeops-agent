"use strict";

Views.sync = {
  async mount(root) {
    const s = await api.get("/api/sync/status");
    let loadedAt = Date.now();
    if (State.view !== "sync") return;
    const sources = {pos:"POS 收银系统", inventory:"库存系统"};
    const types = {full:"全量", incremental:"增量", manual:"补同步"};
    const labels = {success:"成功", failed:"失败", partial:"部分成功", running:"执行中"};
    const stamp = t => t ? escapeHtml(t.slice(0,19).replace("T"," ")) : "暂无";
    const disabled = s.enabled ? "" : "disabled";
    const stats = [
      ["今日任务", s.runs], ["已结束任务成功率", s.finished ? (s.success*100/s.finished).toFixed(1)+"%" : "—"],
      ["今日写入批次", s.writes], ["今日错误", s.errors]
    ];
    root.innerHTML = `<div class="view" id="sync-page" style="display:grid;gap:16px;grid-template-columns:minmax(0,1fr)">
      <section class="panel"><div class="panel-head"><div>
        <div class="panel-title"><span class="bar"></span>集团数据源 · ${s.stores} 家门店</div>
        <div class="panel-sub">${s.enabled ? "集团级设置 · 同步范围独立于当前门店和区域" : "当前环境未配置上游接口"}</div></div>
        <button class="btn" data-op="reload">刷新</button></div>
        <div class="panel-body ops-grid">${Object.entries(sources).map(([key,name]) => `
          <div class="ops-tile"><div class="flex gap8 wrap"><strong>${name}</strong>
            <span class="tag tag-gray" data-rate="${key}"></span></div>
            <div class="small muted mt12" data-clock="${key}"></div>
            ${s.scheduled ? `<form data-plan="${key}" class="live-filters">
            <label><input type="checkbox" name="active" ${s.timing.sources[key].active?"checked":""}> 自动同步</label>
            <label>每 <input class="input" name="minutes" type="number" min="1" max="1440" required value="${s.intervals[key]}" style="width:78px"> 分钟</label>
            <button class="btn btn-sm" type="submit">保存</button></form>` : ""}
            <div class="flex gap8 mt12"><button class="btn btn-sm" data-op="check" data-key="${key}" ${disabled}>测试连接</button>
            <button class="btn btn-sm" data-op="run" data-key="${key}" ${disabled}>增量同步</button></div>
          </div>`).join("")}</div>
        <div class="live-note plan-note">${s.enabled ?
          (s.timing.demo?"模拟数据 · ":"")+(s.scheduled?"按服务器时间从零点起计。暂停仅影响该来源的定时拉取和补同步，仍可手动同步，服务启动时仍会拉取。":"定时服务未运行，请在服务端启用 SCHEDULER_ENABLED 后重启。")+" 网络超时或临时服务错误最多自动重试 3 次。"
          :"当前只展示本地数据。需要体验自动更新时，请双击 StoreOps-Sync.cmd 或在项目目录运行 python scripts/start_demo.py，打开终端提示的新地址。真实数据源需由管理员配置接口和密钥。"}</div>
        <form class="panel-body flex gap8 wrap" id="sync-form">
          <select class="select" name="source" aria-label="选择来源"><option value="all">全部来源</option><option value="pos">POS</option><option value="inventory">库存</option></select>
          <select class="select" name="sync_type" aria-label="同步方式"><option value="incremental">增量同步</option><option value="full">全量同步</option><option value="manual">指定日期补同步</option></select>
          <div class="flex gap8 wrap" id="sync-range" style="display:none">
            <select name="region" class="select" aria-label="区域"><option value="">全部区域</option>
            ${State.meta.regions.map(r=>`<option>${escapeHtml(r.name)}</option>`).join("")}</select>
            <input class="input" name="store_id" placeholder="门店编号（可选）" style="width:145px">
            ${["start_date","end_date"].map((k,i)=>`<label>${i?"至":"从"} <input type="date" class="input" name="${k}" max="${s.today}" value="${s.today}" required></label>`).join("")}
          </div><button class="btn btn-primary" ${disabled}>立即同步</button>
        </form></section>
      <div class="ops-grid" style="grid-template-columns:repeat(auto-fit,minmax(145px,1fr))">${stats.map(([k,v])=>
        `<div class="ops-tile"><div class="label">${k}</div><div class="value">${v}</div></div>`).join("")}</div>
      <section class="panel"><div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>最近同步任务</h3>
        <div class="panel-sub">每个来源按门店和营业日计一批，显示最近 30 次任务</div></div></div>
        <div class="panel-body" style="overflow:auto"><table class="data-table" style="white-space:nowrap">
        <thead><tr><th>开始时间</th><th>来源</th><th>类型</th><th>拉取</th><th>新增</th><th>更新</th><th>错误</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>${s.tasks.map(t=>`<tr><td>${stamp(t.started_at)}</td><td>${sources[t.source]}</td><td>${types[t.sync_type]}</td>
          <td>${t.total_count}</td><td>${t.inserted_count}</td><td>${t.updated_count}</td><td>${t.failed_count}</td>
          <td><span class="tag ${t.status==="success"?"tag-ok":t.failed_count?"tag-high":"tag-gray"}">${labels[t.status]}</span></td>
          <td><button class="btn btn-sm" data-op="detail" data-key="${t.id}">详情</button></td></tr>`).join("") ||
          '<tr><td colspan="9">暂无同步任务</td></tr>'}</tbody></table></div>
      </section></div>`;
    const page = $("#sync-page");
    const updateClock = () => {
      for(const [key,p] of Object.entries(s.timing.sources)){
        const wait=Math.max(0,p.seconds-Math.floor((Date.now()-loadedAt)/1000));
        const minutes=Math.floor(wait/60);
        const alert=p.status==="failed"?"同步失败":p.status==="partial"?"部分失败":p.status==="running"?"同步中":
          s.enabled && (!p.snapshot || (Date.parse(s.timing.now)-Date.parse(p.snapshot))>120000*p.minutes)?"快照可能过期":"";
        const node=page.querySelector('[data-clock="'+key+'"]');
        page.querySelector('[data-rate="'+key+'"]').textContent=p.running?"每 "+p.minutes+" 分钟":s.scheduled?"已暂停":"未定时";
        node.textContent="成功快照 "+stamp(p.snapshot)+(alert?" · "+alert:"")+(p.running?"\n下次计划 "+stamp(p.next_at)+" · "+minutes+" 分 "+wait%60+" 秒":"");
        node.classList.toggle("sync-alert",!!alert);
      }
    };
    updateClock();
    let polling=false;
    const timer=setInterval(async()=>{
      if(!page.isConnected){clearInterval(timer);return;}
      if(document.hidden)return;
      updateClock();
      if(!s.enabled || polling || (Date.now()-loadedAt<15000 && !Object.values(s.timing.sources).some(p=>p.running && p.seconds*1000+1200<Date.now()-loadedAt)))return;
      polling=true;
      try {
        const data=await api.get("/api/sync/status");
        if(!page.isConnected)return;
        if((JSON.stringify(data.tasks)!==JSON.stringify(s.tasks) ||
            Object.keys(sources).some(k=>data.timing.sources[k].active!==s.timing.sources[k].active || data.intervals[k]!==s.timing.sources[k].minutes))
            && !page.querySelector("input:focus,select:focus,[data-dirty],button:disabled[data-op=run]")){
          await Views.sync.mount(root);return;
        }
        s.timing=data.timing;loadedAt=Date.now();updateClock();
        for(const plan of page.querySelectorAll("[data-plan]:not([data-dirty])")){
          if(plan.matches(":focus-within")) continue;
          const source=plan.dataset.plan;
          plan.elements.active.checked=s.timing.sources[source].active;
          plan.elements.minutes.value=s.timing.sources[source].minutes;
        }
      } catch(e){loadedAt=Date.now();page.querySelector(".panel-sub").textContent="状态读取失败，请刷新重试";}
      finally{polling=false;}
    },1000);
    page.oninput=e=>{if(e.target.form)e.target.form.dataset.dirty="1";};
    for(const plan of page.querySelectorAll("[data-plan]")){
      plan.onsubmit=async e=>{
        e.preventDefault();
        const button=plan.querySelector("button");
        button.disabled=true;
        try {
          const source=plan.dataset.plan;
          s.timing=await api.post("/api/sync/plan",{source,active:plan.elements.active.checked,minutes:Number(plan.elements.minutes.value)});
          loadedAt=Date.now();updateClock();delete plan.dataset.dirty;
          toast(sources[source]+"计划已保存","ok");
        } catch(err){toast(err.message,"err");}
        finally{button.disabled=false;}
      };
    }
    const form = $("#sync-form");
    form.elements.sync_type.onchange = () => {
      $("#sync-range").style.display = form.elements.sync_type.value==="manual" ? "flex":"none";
    };
    const execute = async (btn, op, key, body) => {
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = "处理中…";
      try {
        if (op==="detail") {
          const {task:t,errors} = await api.get("/api/sync/tasks/"+key);
          openModal({title:"同步任务 #"+t.id, body:`<p>${sources[t.source]} · ${labels[t.status]} · ${escapeHtml(t.region||"全国")} ${escapeHtml(t.store_id)}</p>
            <p>营业日　${t.start_date} 至 ${t.end_date}</p><p>结束时间　${stamp(t.finished_at)}</p>
            <p>错误明细（最多 100 条）</p>${errors.map(e=>`<p style="overflow-wrap:anywhere">${escapeHtml(e)}</p>`).join("")||"无"}`});
          return;
        }
        if (op==="check") {
          const r = await api.post("/api/sync/test/"+key);
          toast(sources[key]+(r.ok?"连接正常":"来源不匹配"),r.ok?"ok":"err");
          return;
        }
        if (op==="run") {
          const r = await api.post("/api/sync/run",body||{source:key});
          toast(r.tasks.map(t=>sources[t.source]+" "+labels[t.status]).join("，"),r.tasks.every(t=>t.status==="success")?"ok":"err");
        }
        State.meta = await api.get("/api/meta");
        renderSidebarStatus();
        if (State.view==="sync") await Views.sync.mount(root);
      } catch(e) { toast(e.message,"err"); }
      finally { btn.textContent=label; btn.disabled=false; }
    };
    $$("[data-op]",root).forEach(b=>b.onclick=()=>execute(b,b.dataset.op,b.dataset.key));
    form.onsubmit = e => {
      e.preventDefault();
      const values = Object.fromEntries(new FormData(form));
      const {source,sync_type} = values;
      execute(form.querySelector("button"),"run",null,sync_type==="manual"?values:{source,sync_type});
    };
  }
};
