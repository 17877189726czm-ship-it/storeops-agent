"use strict";

// Keep drafts local until the user confirms a measure that was actually taken.
const Followups = (() => {
  const url = "/api/diagnosis/followups", esc = escapeHtml;
  function record(item, saved, back) {
    const {store_id, day, kind, subject} = item;
    const modal = openModal({title:"记录已执行措施", body:`
      <div class="follow-log">
        <strong>${esc(item.store)} · ${esc(item.title)}</strong>
        <span>问题日期 ${esc(day)} · ${esc(store_id)}</span>
        <label for="follow-note">实际做了什么？</label>
        <textarea id="follow-note" maxlength="300" rows="4" placeholder="请填写已经完成的具体措施"></textarea>
        <small>按今天登记执行日期，保存后保留原始记录。请勿填写顾客或员工隐私。</small>
        <span role="alert" class="follow-error"></span>
      </div>`,footer:`<button class="btn" id="follow-cancel">取消</button>
        <button class="btn btn-primary" id="follow-submit">确认已执行</button>`});
    const note = $("#follow-note", modal), submit = $("#follow-submit", modal);
    $("#follow-cancel", modal).onclick = back || closeModal;
    submit.onclick = async () => {
      const action = note.value.trim(), error = $(".follow-error",modal);
      if (!action) {error.textContent="请先填写实际措施";note.focus();return;}
      submit.disabled = note.disabled = $("#follow-cancel",modal).disabled = true;
      try {
        await api.post(url,{store_id, day, kind, subject, action});
      } catch(e) {
        if (!submit.isConnected) return;
        error.textContent=e.message;
        submit.disabled = note.disabled = $("#follow-cancel",modal).disabled = false;
        return;
      }
      if (!submit.isConnected) return;
      closeModal();
      toast("已记录，可在工作跟进中查看后续变化","ok");
      try { await saved(); } catch { toast("已保存，请刷新列表","warn"); }
    };
    note.focus();
  }

  function open(refresh, done=false, page=1) {
    const query = scopeQuery();
    const modal = openModal({title:scopeLabel()+" · 工作跟进",body:`
      <div class="follow-tabs">
        <button class="btn" aria-pressed="${!done}">待跟进</button>
        <button class="btn" aria-pressed="${done}">已执行与效果</button>
      </div>
      <section id="follow-list" aria-live="polite">正在加载…</section>`});
    const list = $("#follow-list",modal);
    $$(".follow-tabs button",modal).forEach((button,i)=>button.onclick=()=>open(refresh,!!i));
    const reload = () => open(refresh,done,page);
    api.get(url+query+(query?"&":"?")+"page="+page+"&done="+done).then(data=>{
      if (!list.isConnected || query!==scopeQuery()) return;
      const info = done ? "经营指标对比执行次日与上周同一天，库存对比登记时与后续最新快照。变化不代表措施的因果效果。"
        : "按风险排序，包含未完成的诊断和当前库存风险。采纳建议后仍需记录实际措施。";
      list.innerHTML=`<p class="follow-info">${esc(info)}</p><strong>共 ${data.total} 项</strong>`+
        data.items.map((item,i)=>`<article class="follow-entry">
          <small>${esc(item.day)} · ${esc(item.store)} · ${esc(item.status || "已执行")}</small>
          <strong>${esc(item.title)}</strong>
          ${done ? `<p>${esc(item.action)}</p><small>${esc(item.actor)} · ${esc(item.created.slice(0,16).replace("T"," "))}</small>
            <div class="follow-outcome">${esc(item.outcome)}</div>` :
            `<p>${esc(item.hint)}</p><button class="btn btn-soft" data-log-action="${i}">记录已执行措施</button>`}
        </article>`).join("")+
        (!data.total ? `<p class="follow-info">${done?"尚未登记执行措施":"当前范围暂无待跟进事项"}</p>`:"")+
        `<div class="follow-tabs">${page>1?'<button class="btn" id="follow-prev">上一页</button>':""}
        ${page*12<data.total?'<button class="btn" id="follow-next">下一页</button>':""}</div>`;
      $$(".follow-entry button",list).forEach(button=>button.onclick=()=>{
        record(data.items[button.dataset.logAction],()=>{
          refresh();
          open(refresh,true);
        },reload);
      });
      if ($("#follow-prev",list)) $("#follow-prev",list).onclick=()=>open(refresh,done,page-1);
      if ($("#follow-next",list)) $("#follow-next",list).onclick=()=>open(refresh,done,page+1);
    }).catch(e=>{
      if (!list.isConnected) return;
      list.textContent=e.message;
      const retry=document.createElement("button");
      retry.className="btn";retry.textContent="重试";retry.onclick=reload;
      list.append(retry);
    });
  }
  return {open,record};
})();
