"use strict";

// 14B / 14E 的异常分支会以正常 HTTP 响应返回固定文案。只匹配完整回复。
const serviceFallbacks = new Set([
  "经营服务暂时无法完成请求。请稍后带上门店或区域及日期重试。若持续失败，请联系管理员。",
  "暂时无法识别本次问题。请稍后重新输入完整的经营问题。",
  "暂时无法生成制度解答。请稍后重新提问，或向区域运营核对制度原文。",
  "知识检索服务暂不可用，请稍后重试。涉及审批时请核对制度原文。"
]);

function qaReplyState(res) {
  if (res.mode === "chatflow" && (res.fallback || serviceFallbacks.has(res.answer_md?.trim()))) {
    return {pending:false, error:res.answer_md, retry:true, failedReply:res};
  }
  return {pending:false, res};
}

function qaFailureState(err, cloud) {
  return {pending:false, error:err.message || "请求失败",
    retry:cloud && err.safeRetry === true && [502,504].includes(err.status),
    restart:cloud && err.status === 409};
}

function decisionHtml(res, index) {
  if (res.mode !== "chatflow" || !res.advice) return "";
  const current = res.decision?.decision;
  const button = (key,label) => `<button type="button" class="chip" data-choice="${key}" data-idx="${index}"
       aria-pressed="${current===key}" ${current===key?"disabled":""}>${label}</button>`;
  return `<div class="qa-choice">
    <div><strong>${escapeHtml(res.advice.kind)} · ${escapeHtml(res.advice.day)}</strong>
    <span role="status">${escapeHtml(res.decision?.label || "待处理")}</span></div>
    ${button("adopt","采纳建议")} ${button("decline","不采纳")}
    ${current && current!=="undo" ? button("undo","撤销记录") : ""}
    <button type="button" class="chip" data-notice="${index}">企微推送预览</button>
    <small>采纳仅记录意向，不会自动调班、下单或发送通知。</small></div>`;
}

async function saveChoice(btn) {
  const index = Number(btn.dataset.idx);
  const res = State.qaThread[index]?.res;
  const box = btn.closest(".qa-choice");
  if (!box || !res?.advice || res.saving) return;
  res.saving = true;
  box.setAttribute("aria-busy","true");
  try {
    res.decision = await api.post("/api/workflows/chatflow/"+res.log_id+"/decision",
      {session_id:res.session_id,decision:btn.dataset.choice});
    toast(res.decision.label+" · 已保存至建议记录","ok");
  } catch (err) {
    toast(err.message || "记录保存失败，请重试","err");
  } finally {
    res.saving = false;
    if (State.qaThread[index]?.res === res) box.outerHTML = decisionHtml(res,index);
  }
}

function bindChatflowTools(root) {
  const tools = root.querySelector("#qa-tools");
  const history = tools.querySelector("[data-history]");
  const report = tools.querySelector("[data-report]");
  history.onclick = async () => {
    history.disabled = true;
    try {
      const rows = await api.get("/api/workflows/chatflow/decisions");
      if (!tools.isConnected || tools.hidden) return;
      const body = rows.map(r => `<div class="qa-choice"><strong>${escapeHtml(r.kind)} · ${escapeHtml(r.day)}</strong>
        <span>${escapeHtml(r.label)}</span><small>记录 #${escapeHtml(r.log_id)} · ${escapeHtml(r.time)}</small></div>`).join("");
      openModal({title:"本账号 · 本店最近 20 次操作",body:body || "暂无建议处理记录。"});
    } catch(err) { toast(err.message,"err"); }
    finally { history.disabled = false; }
  };
  report.onclick = async () => {
    if (State.qaBusy || State.qaThread.some(m=>m.res?.saving)) return toast("请等待当前操作完成","warn");
    if (!State.qaThread.some(m=>m.res?.mode==="chatflow")) return toast("请先完成一次云端问数","warn");
    report.disabled = true;
    try {
      const name = await downloadFile("/api/workflows/chatflow/report", {
        method:"POST",body:{session_id:State.qaSessionId},fallback:"经营分析报告.md"
      });
      toast("已导出 "+name,"ok");
    } catch(err) { toast(err.message,"err"); }
    finally { report.disabled = false; }
  };
  return tools;
}
