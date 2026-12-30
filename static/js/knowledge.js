"use strict";

Views.knowledge = {
  async mount(root) {
    const esc=escapeHtml, manage=true;
    root.innerHTML=`<div class="view library">
      <header class="lib-head">
        <div><h2>经营知识库</h2><p>查找指标口径、门店制度和操作指引。问答只引用当前范围内生效的版本。</p></div>
        ${manage?`<div class="lib-actions">
          <button class="btn" id="kb-trash">回收站</button>
          <button class="btn" id="kb-new">＋ 新建文档</button>
          <button class="btn btn-primary" id="kb-upload">↑ 上传文档</button>
          <input type="file" id="kb-file" accept=".pdf,.docx,.xlsx,.txt,.md,.markdown" multiple hidden>
        </div>`:""}
      </header>
      <div id="kb-mode"><button data-mode="active" aria-pressed="true">当前有效</button><button data-mode="manage" aria-pressed="false">我可维护</button></div>
      <section class="lib-box">
        <form class="lib-search">
          <input class="input" type="search" id="kb-q" maxlength="200" aria-label="搜索知识库" placeholder="搜索标题、正文、标签或来源">
          <button class="btn btn-primary" id="kb-search-btn">检索</button>
        </form>
        <div id="kb-filters" class="kb-filters"></div>
      </section>
      <div class="lib-line"><strong id="kb-count">文档</strong><button class="panel-link" id="kb-reset" hidden>清除筛选</button>
        ${manage?'<span>可拖入 PDF、DOCX、XLSX、TXT、Markdown · 每次最多 10 个文件，每个 10 MB</span>':""}</div>
      <div class="kb-grid" id="kb-grid"></div>
      <dialog class="kb-dialog"></dialog>
    </div>`;
    const box=$(".library",root), dialog=$("dialog",box), grid=$("#kb-grid",box);
    const query=$("#kb-q",box), filters=$("#kb-filters",box);
    let category="", types=[], seq=0, dirty=false, saving=false, recent=new Set();
    const tags=d=>d.tags.split(",").filter(Boolean).map(t=>`<span class="kb-tag">${esc(t)}</span>`).join("");
    const badge=d=>`<span class="lib-type">${esc(d.doc_type)}</span>`;
    const empty=message=>`<div class="lib-empty">${esc(message)}</div>`;
    const error=e=>{
      const alert=$("[role=alert]",dialog);
      if(dialog.open && alert){alert.textContent=e.message;alert.scrollIntoView({block:"nearest"});}
      else toast(e.message,"err");
    };

    let managing=false;
    const scopeName=d=>d.scope_type==="store"?(State.meta.stores.find(s=>s.id===d.scope_value)?.name||d.scope_value):
      d.scope_type==="region"?d.scope_value+"区域":"集团";
    const labels={active:"生效中",scheduled:"待生效",expired:"已失效",archived:"已归档"};
    const roles={all:"所有角色",ops:"区域运营",manager:"店长"};
    const date=v=>v?esc(v.slice(0,16).replace("T"," ")):"";
    const range=d=>(date(d.starts_at)||"发布时")+" 至 "+(date(d.ends_at)||"长期");
    const info=d=>`<div class="kb-policy"><b class="status-${d.status}">V${d.version} · ${labels[d.status]}</b>
      <span>${esc(scopeName(d))} · ${roles[d.audience]}</span>
      ${d.status==="scheduled"&&d.active_version?`<span>当前使用 V${d.active_version}</span>`:""}</div>`;
    const tab=$("#kb-mode",box);
    function mode(on){
      managing=on;
      tab.querySelectorAll("button").forEach(btn=>btn.setAttribute("aria-pressed",String(on===(btn.dataset.mode==="manage"))));
    }
    tab.onclick=e=>{
      if(!e.target.dataset.mode)return;
      mode(e.target.dataset.mode==="manage");
      reset();
    };
    const base="/api/knowledge/docs/";
    async function revisions(d){
      const {items}=await api.get(base+d.id+"/history");
      if(!box.isConnected)return;
      show("版本历史",`<p class="lib-hint">恢复会立即发布一个长期有效的新版本，保留历史记录，并取代尚未生效的计划。</p>
        ${items.map(r=>`<details class="kb-revision" ${r.version===items[0].version?"open":""}>
          <summary>V${r.version} · ${labels[r.status]}　${esc(r.title)}</summary>
          <p>${date(r.published_at)}　${esc(r.author)}${r.restored_from?" · 恢复自 V"+r.restored_from:""}</p>
          <p>${esc(scopeName(r))} · ${roles[r.audience]} · ${range(r)}</p>
          <div class="kb-content">${esc(r.content)}</div>
          ${r.status==="scheduled" || (r.status==="active"&&r===items[0])?"":`<button class="btn btn-sm" data-rollback="${r.version}">恢复 V${r.version}</button>`}
        </details>`).join("")}`,'<button class="btn" data-close>关闭</button>');
      dialog.querySelectorAll("[data-rollback]").forEach(b=>b.onclick=()=>{
        const n=b.dataset.rollback;
        if(!confirm("确认将 V"+n+" 作为新版本立即发布？失效时间将清空，并取代待生效版本。"))return;
        commit(()=>api.post(base+d.id+"/rollback/"+n+"?expected="+stamp(items[0])),"已恢复为新版本");
      });
    }
    function policyInputs(d){
      const target=d.id?d.scope_type+":"+d.scope_value:limitedAccount?State.scope.type+":"+State.scope.value:"group:";
      const all=[["group:","全集团"],...State.meta.regions.map(r=>["region:"+r.name,r.name+"区域"]),
        ...State.meta.stores.map(s=>["store:"+s.id,s.name+" · "+s.id])];
      const choices=limitedAccount||d.id?all.filter(([v])=>v===target):all;
      if(!choices.length)choices.push([target,scopeName(d)]);
      const opt=(v,label,current)=>`<option value="${esc(v)}" ${v===current?"selected":""}>${esc(label)}</option>`;
      return `<label>适用范围<select class="select" name="target" ${limitedAccount||d.id?"disabled":""}>${choices.map(([v,l])=>opt(v,l,target)).join("")}</select></label>
        <label>可见角色<select class="select" name="audience">${Object.entries(roles).filter(([v])=>!limitedAccount||v==="all"||v===State.role).map(([v,l])=>opt(v,l,d.audience||"all")).join("")}</select></label>
        <label>生效时间 · 留空立即生效<input type="datetime-local" class="input" name="starts_at" value="${d.status==="scheduled"?d.starts_at.slice(0,16):""}"></label>
        <label>失效时间 · 留空长期有效<input type="datetime-local" class="input" name="ends_at" value="${d.ends_at&&d.status!=="expired"?d.ends_at.slice(0,16):""}"></label>`;
    }


    async function load(){
      const serial=++seq;
      const params=new URLSearchParams(scopeQuery());params.set("compact","true");
      if(query.value.trim()) params.set("q",query.value.trim());
      if(category) params.set("doc_type",category);
      grid.innerHTML=loadingHtml("读取知识库…");
      try{
        const data=await api.get(managing?"/api/knowledge/manage":"/api/knowledge/docs?"+params);
        if(managing){
          data.doc_types=[...new Set([...types,...data.items.map(d=>d.doc_type)])];
          const term=query.value.trim().toLowerCase();
          data.items=data.items.filter(d=>(!category||category===d.doc_type) && [d.title,d.source,d.tags,d.content].join(" ").toLowerCase().includes(term));
          data.items.forEach(d=>d.snippet=d.content.slice(0,120));
          data.total=data.items.length;
        }
        if(!box.isConnected || seq!==serial)return;
        types=data.doc_types;
        filters.innerHTML=["",...types].map(t=>`<button class="kb-filter ${t===category?"active":""}" aria-pressed="${t===category}" data-type="${esc(t)}">${esc(t||"全部")}</button>`).join("");
        $("#kb-count",box).textContent=`${category||"全部文档"} · ${data.total} 篇`;
        $("#kb-reset",box).hidden=!(category||query.value);
        if(!params.has("q")) data.items.sort((a,b)=>Number(recent.has(b.id))-Number(recent.has(a.id)));
        grid.innerHTML=data.items.map(d=>`<article class="kb-card" data-doc="${d.id}">
          <div class="kb-top">${badge(d)}
            ${d.editable?'<button class="panel-link" data-edit>编辑</button>':""}</div>
          ${info(d)}
          <h3><button class="lib-title">${esc(d.title)}</button></h3>
          <p class="kb-snippet">${esc(d.snippet)}</p>
          <div class="kb-foot"><span>${esc(d.source)}</span><div class="kb-tags">${tags(d)}</div></div>
        </article>`).join("") || empty(category||query.value?"没有找到匹配文档，试试其他关键词或清除筛选。":"还没有文档。");
      }catch(e){if(serial===seq)grid.innerHTML=empty(e.message)+'<button id="kb-retry" class="btn">重试</button>';}
    }
    const reset=()=>{query.value="";category="";return load();};
    $(".lib-search",box).onsubmit=e=>{e.preventDefault();load();};
    query.oninput=()=>{if(!query.value)load();};
    $("#kb-reset",box).onclick=reset;
    filters.onclick=e=>{
      const btn=e.target.closest("[data-type]");
      if(btn){category=btn.dataset.type;load();}
    };

    let activeReader=null;
    function close(){
      if(saving || (dirty && !confirm("有尚未发布的内容，确定放弃修改？")))return;
      activeReader?.abort();
      dirty=false;
      dialog.close();
      dialog.replaceChildren();
    }
    dialog.oncancel=e=>{e.preventDefault();close();};
    dialog.onclick=e=>{if(e.target.closest("[data-close]"))close();};
    const beforeLeave=e=>{if(dirty){e.preventDefault();e.returnValue="";}};
    dialog.onclose=()=>{if(!dialog.open)window.removeEventListener("beforeunload",beforeLeave);};
    function show(title,body,footer){
      if(!box.isConnected)return;
      dirty=false;
      dialog.innerHTML=`<header><h2 id="lib-heading">${esc(title)}</h2><button data-close aria-label="关闭">×</button></header>
        <div class="lib-body">${body}</div>
        <div role="alert"></div><footer>${footer}</footer>`;
      dialog.setAttribute("aria-labelledby","lib-heading");
      if(!dialog.open)dialog.showModal();
      $(".lib-body",dialog).scrollTop=0;
      window.addEventListener("beforeunload",beforeLeave);
    }
    async function commit(request,message){
      if(saving)return;
      saving=true;
      const buttons=[...dialog.querySelectorAll("button,input,select,textarea")];
      buttons.forEach(b=>b.disabled=true);
      try{
        const result=await request();
        recent=new Set((result.items||[result]).map(d=>d.id));
        dirty=false;saving=false;close();
        toast(message,"ok");
        if(result.version || result.items) mode(true);
        await reset();
        if(box.isConnected && recent.size && grid.querySelector(".kb-card"))grid.scrollIntoView({block:"nearest"});
      }catch(e){error(e);}
      finally{saving=false;buttons.forEach(b=>b.disabled=false);}
    }
    const stamp=d=>encodeURIComponent(d.updated_at);
    const cancel='<button class="btn" data-close>取消</button>';
    function detail(d){
      show(d.title,`<div class="lib-meta">${badge(d)}<span>${esc(d.source)}</span>${tags(d)}</div>
        ${info(d)}<p class="lib-hint">有效期（北京时间）　${range(d)}</p>
        <div class="kb-content">${esc(d.content)}</div>`,
        `${d.editable?'<button class="btn lib-danger" id="kb-delete">移入回收站</button><button class="btn" id="kb-history">版本历史</button><button class="btn btn-primary" id="kb-edit">编辑文档</button>':""}
          <button class="btn" id="kb-modal-close" data-close>关闭</button>`);
      if(!d.editable)return;
      $("#kb-history",dialog).onclick=()=>revisions(d).catch(error);
      $("#kb-edit",dialog).onclick=()=>latest(d.id).then(row=>edit([row])).catch(error);
      $("#kb-delete",dialog).onclick=()=>{
        show("移入回收站？",`<p>《${esc(d.title)}》及其全部版本将从适用范围和后续检索中移除。已生成的历史回答不会改变，可从回收站恢复原文。</p>`,
          cancel+'<button class="btn lib-danger" id="kb-confirm">确认移入回收站</button>');
        $("#kb-confirm",dialog).onclick=()=>commit(()=>api.request("/api/knowledge/docs/"+d.id+"?expected="+stamp(d),{method:"DELETE"}),"已移入回收站");
      };
    }
    async function latest(id){
      const {items}=await api.get(base+id+"/history");
      return items[0];
    }
    grid.onclick=async e=>{
      if(e.target.closest("#kb-retry"))return load();
      const card=e.target.closest("[data-doc]");
      if(!card)return;
      try{
        const d=managing||e.target.closest("[data-edit]")?await latest(card.dataset.doc):await api.get(base+card.dataset.doc+scopeQuery());
        if(!box.isConnected || dialog.open)return;
        if(manage && e.target.closest("[data-edit]"))edit([d]);else detail(d);
      }catch(err){error(err);}
    };
    if(!manage){await load();return;}

    function edit(docs,importing=false,notices=[]){
      const existing=docs[0].id, batch=docs.length>1;
      const options=[...new Set([...types,"门店制度","其他",...docs.map(d=>d.doc_type).filter(Boolean)])];
      const form=docs.map((d,i)=>`<fieldset>
        ${batch?`<legend>文档 ${i+1} / ${docs.length}</legend>`:""}
        ${importing?`<div class="kb-readout">来源 · ${esc(d.source)}　 ${d.content.length} 字 · 预计 ${d.segments} 个检索段落</div>`:""}
        <label>文档标题<input class="input" name="title" required maxlength="120" placeholder="例如：会员折扣审批制度" value="${esc(d.title)}"></label>
        <label>分类<select class="select" name="doc_type">${options.map(t=>`<option ${t===(d.doc_type||category||"门店制度")?"selected":""}>${esc(t)}</option>`).join("")}</select></label>
        <label>来源<input class="input" name="source" required maxlength="60" value="${esc(d.source||"运营中心")}" placeholder="发布部门或原始资料"></label>
        <label>标签（选填）<input class="input" name="tags" maxlength="200" value="${esc(d.tags)}" placeholder="折扣，会员，审批"></label>
        ${policyInputs(d)}
        <label class="lib-text">正文<textarea class="input" name="content" required maxlength="15000" rows="${batch?5:10}" placeholder="在这里输入或粘贴制度、指标口径和操作流程…">${esc(d.content)}</textarea>
          <small></small></label>
        </fieldset>`).join("");
      show(existing?"编辑文档":importing?"核对导入内容":"新建文档",
        `<p class="lib-hint">时间按北京时间填写。到期后停止检索，不会自动恢复旧版。文档归属发布后固定。</p>
          ${importing?'<p class="kb-auto">已按文件名和正文推荐标题、分类与标签。请核对后发布，原文件不留存。</p>':""}
          ${notices.length?`<ul class="kb-warn">${notices.map(w=>`<li>${esc(w)}</li>`).join("")}</ul>`:""}
          ${existing?`<p class="kb-auto">编辑 V${docs[0].version}，保存后生成 V${docs[0].version+1}。新计划会取代之前的待生效版本。</p>`:""}
          <form id="kb-editor">${form}</form>`,
        cancel+`<button class="btn btn-primary" id="kb-save" type="submit" form="kb-editor">${existing?"保存修改":batch?"发布 "+docs.length+" 篇":"发布文档"}</button>`);
      dirty=importing;
      const editor=$("#kb-editor",dialog);
      const count=field=>{
        field.nextElementSibling.textContent=field.value.length+" / 15000";
      };
      editor.querySelectorAll("textarea").forEach(count);
      editor.oninput=e=>{
        dirty=true;
        if(e.target.name==="content")count(e.target);
        e.target.setCustomValidity("");
      };
      editor.onsubmit=e=>{
        e.preventDefault();
        const items=[];
        for(const set of editor.querySelectorAll("fieldset")){
          const data={};
          for(const field of set.elements){
            if(field.required && !field.value.trim()){
              field.setCustomValidity("请填写有效内容");field.reportValidity();return;
            }
            data[field.name]=field.value.trim();
          }
          const split=data.target.indexOf(":");
          data.scope_type=data.target.slice(0,split);
          data.scope_value=data.target.slice(split+1);
          delete data.target;
          data.starts_at=data.starts_at||null;
          data.ends_at=data.ends_at||null;
          if(data.starts_at && data.ends_at && data.starts_at>=data.ends_at){
            error(new Error("失效时间应晚于生效时间"));return;
          }
          items.push(data);
        }
        commit(()=>existing?api.put("/api/knowledge/docs/"+existing+"?expected="+stamp(docs[0]),items[0]):
          batch?api.post("/api/knowledge/import",{items}):api.post("/api/knowledge/docs",items[0]),
          existing?"已保存为新版本":"已保存 "+items.length+" 篇文档");
      };
      if(!importing)editor.querySelector("input").focus();
    }
    $("#kb-new",box).onclick=()=>edit([{}]);
    const file=$("#kb-file",box);
    $("#kb-upload",box).onclick=()=>file.click();
    file.onchange=()=>{const files=Array.from(file.files);file.value="";readFiles(files);};
    box.ondragover=e=>{e.preventDefault();box.classList.add("dragging");};
    box.ondragleave=e=>{if(!box.contains(e.relatedTarget))box.classList.remove("dragging");};
    box.ondrop=e=>{e.preventDefault();box.classList.remove("dragging");readFiles([...e.dataTransfer.files]);};
    async function readFiles(files){
      if(!files.length || dialog.open)return;
      if(files.length>10)return toast("每次最多导入 10 个文件，请分批选择。","warn");
      const docs=[],notices=[], failures=[];
      const controller=new AbortController();
      show("读取文档",'<div class="kb-reading"><p role="status"></p><progress></progress></div>',cancel);
      const progress=$("progress",dialog), status=$("[role=status]",dialog);
      progress.max=files.length;
      activeReader=controller;
      try{
        for(const [i,f] of files.entries()){
          if(!dialog.open || controller.signal.aborted)return;
          status.textContent=`正在解析 ${i+1}/${files.length} · ${f.name}`;
          progress.value=i;
          try{
            if(!/\.(txt|md|markdown|xlsx|docx|pdf)$/i.test(f.name))throw Error("仅支持 PDF、DOCX、XLSX、TXT 和 Markdown。旧版 Office 请先另存为新格式。");
            if(!f.size || f.size>10*1024*1024)throw Error("请选择非空文件，每个文件最多 10 MB。");
            const headers={"Content-Type":"application/octet-stream"};
            if(loginToken)headers.Authorization="Bearer "+loginToken;
            const response=await fetch("/api/knowledge/preview?filename="+encodeURIComponent(f.name),
              {method:"POST",headers,body:f,signal:controller.signal});
            if(response.status===401 && loginToken){location.reload();return;}
            const data=await response.json().catch(()=>null);
            if(!response.ok || !data?.items)throw Error(typeof data?.detail==="string"?data.detail:"读取失败，请检查文件或服务状态。");
            docs.push(...data.items);
            if(data.items.length>1)notices.push(`${f.name} 已按段落拆成 ${data.items.length} 篇，每篇可单独修改。`);
            for(const message of data.warnings)notices.push(f.name+" · "+message);
          }catch(e){
            if(controller.signal.aborted)return;
            failures.push(f.name+" · "+(e instanceof TypeError?"无法连接解析服务，请重试。":e.message));
          }
        }
        if(!dialog.open || controller.signal.aborted)return;
        if(docs.length>10){
          failures.push("拆分后共 "+docs.length+" 篇，单次最多发布 10 篇。请分批选择，本次未写入。");
          docs.length=0;
        }
        if(!docs.length){
          show("未导入任何文档",`<ul class="kb-warn">${failures.map(w=>`<li>${esc(w)}</li>`).join("")}</ul>`,'<button class="btn" data-close>关闭</button>');
          return;
        }
        if(failures.length){
          show("部分文件未能解析",`<p>以下文件不会导入。其余 ${docs.length} 篇尚未发布。</p><ul class="kb-warn">${failures.map(w=>`<li>${esc(w)}</li>`).join("")}</ul>`,
            cancel+'<button class="btn btn-primary" id="kb-keep">核对成功的文档</button>');
          $("#kb-keep",dialog).onclick=()=>edit(docs,true,notices);
        }else edit(docs,true,notices);
      }finally{
        if(activeReader===controller)activeReader=null;
      }
    }

    $("#kb-trash",box).onclick=async()=>{
      try{
        const {items}=await api.get("/api/knowledge/trash");
        if(!box.isConnected || dialog.open)return;
        show("回收站",items.length?items.map(d=>`<div class="lib-trash"><div>${esc(d.title)}<p>移除于 ${esc(d.deleted_at.slice(0,16).replace("T"," "))}</p></div>
          <button class="btn" data-restore="${d.id}">恢复</button></div>`).join(""):empty("回收站为空"),'<button class="btn" data-close>关闭</button>');
        dialog.querySelectorAll("[data-restore]").forEach(b=>b.onclick=()=>commit(()=>api.post("/api/knowledge/trash/"+b.dataset.restore+"/restore"),"文档已恢复"));
      }catch(e){error(e);}
    };
    await load();
  }
};
