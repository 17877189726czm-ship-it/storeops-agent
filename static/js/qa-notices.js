"use strict";
const noticeBase = "/api/workflows/chatflow";

async function previewNotice(btn) {
  const r = State.qaThread[Number(btn.dataset.notice)]?.res;
  if (!r?.advice || btn.disabled) return;
  btn.disabled = true;
  try {
    const url = noticeBase+"/"+r.log_id+"/notice";
    const payload = {session_id:r.session_id};
    const preview = await api.post(url,payload);
    if (!btn.isConnected) return;
    const live = preview.mode==="live";
    const dialog = openModal({title:"企微推送预览 · "+preview.store,body:`
      <p class="${live?"notice-live":"muted"}">${live?"真实发送至本店绑定群，请核对群成员和消息内容。":"模拟模式 · 仅在本机记录，不会发到企业微信。"}</p>
      <pre class="notice-text">${escapeHtml(preview.content)}</pre>
      <label>发送时间 <select class="select"><option value="0">立即</option><option value="5">5 分钟后</option><option value="30">30 分钟后</option></select></label>
      <p class="small muted">定时任务需要保持 8016 服务运行。每条建议每种模式限一次。</p>
      <button type="button" class="chip" data-submit>${live?"确认发送到企业微信群":"确认模拟推送"}</button>`});
    const submit = dialog.querySelector("[data-submit]");
    submit.onclick = async ()=>{
      submit.disabled = true;
      try {
        const msg = await api.post(url,{...payload,mode:preview.mode,delay:Number(dialog.querySelector("select").value)});
        toast((msg.duplicate?"已有任务，未重复发送 · ":"")+msg.label,msg.state==="failed"?"err":"info");
        if (submit.isConnected) await showNotices();
      } catch(err) { toast(err.message,"err"); }
      finally { submit.disabled = false; }
    };
  } catch(err) { toast(err.message,"err"); }
  finally { btn.disabled = false; }
}

function noticeCard(m) {
  const esc = escapeHtml;
  const button = (key,label)=>`<button class="chip" data-action="${key}" data-id="${m.id}">${label}</button>`;
  const waiting = ["queued","retry"].includes(m.state);
  const actionable = ["sent","simulated","unknown"].includes(m.state);
  return `<article class="notice-row"><details><summary>${esc(m.content.split("\n")[0])}</summary>
    <pre class="notice-text">${esc(m.content)}</pre></details>
    <p>${m.mode==="live"?"真实群":"本机模拟"} · ${esc(m.label)} · ${esc(m.decision)} · 尝试 ${m.attempts} 次</p>
    <p class="small muted">${waiting?"计划时间 "+esc(m.due)+" ":""}${esc(m.detail)}</p>
    ${waiting?button("cancel","取消任务"):""}
    ${actionable?button("adopt","确认采纳")+" "+button("decline","拒绝建议"):""}
    ${actionable && ["已采纳","未采纳"].includes(m.decision)?button("undo","撤销决定"):""}</article>`;
}

async function showNotices() {
  const dialog = openModal({title:"企微通知 · 本店最近 50 条",body:'<div data-inbox>正在读取…</div>'});
  const out = dialog.querySelector("[data-inbox]");
  try {
    const data = await api.get(noticeBase+"/notices");
    if (!out.isConnected) return;
    out.innerHTML = `<button class="chip" data-refresh>刷新状态</button>
      <p>${escapeHtml(data.store)} · ${data.mode==="live"?"真实群推送":"本机模拟"}。请在此确认或拒绝，群内文字回复不会回写。</p>
      <p class="small muted">处理结果同步至建议记录与使用效果，不会自动下单或调整班次。</p>`+
      (data.items.map(noticeCard).join("") || "暂无通知。请从诊断、排班或备货建议点击企微推送预览。");
    out.querySelector("[data-refresh]").onclick = ()=>showNotices();
    out.querySelectorAll("[data-action]").forEach(btn=>{
      btn.onclick = async ()=>{
        const buttons = out.querySelectorAll("button");
        buttons.forEach(b=>b.disabled=true);
        try {
          const saved = await api.post(noticeBase+"/notices/"+btn.dataset.id+"/action?action="+btn.dataset.action,{});
          if (saved.decision && typeof saved.time==="string") {
            const i = State.qaThread.findIndex(m=>m.res?.log_id===saved.log_id);
            if (i>=0) {
              State.qaThread[i].res.decision = saved;
              const box = document.querySelector('[data-notice="'+i+'"]')?.closest(".qa-choice");
              if (box) box.outerHTML = decisionHtml(State.qaThread[i].res,i);
            }
          }
          if (out.isConnected) await showNotices();
        } catch(err) { toast(err.message,"err"); }
        finally { buttons.forEach(b=>b.disabled=false); }
      };
    });
  } catch(err) { out.textContent = err.message; }
}
