"use strict";
async function bindSquareQA(root, trigger) {
  const path = "/api/qa/square";
  let locations;
  try { ({locations} = await api.get(path)); } catch { return; }
  if (!locations?.length || !root.contains(trigger)) return;
  trigger.hidden = false;
  const panel = document.createElement("dialog");
  panel.id = "square-qa";
  panel.setAttribute("aria-labelledby", "square-title");
  panel.innerHTML = `
    <section class="sq-shell">
      <header><div><small>Square 沙箱 · USD</small><h2 id="square-title">门店交易问答</h2></div>
        <select class="input" aria-label="Square 门店"></select>
        <button class="chip" type="button" data-clear>新对话</button>
        <button class="chip" type="button" data-close>返回原问答</button>
      </header>
      <div class="sq-log" role="log" aria-label="Square 问答记录"></div>
      <div class="sq-shortcuts"></div>
      <label class="sq-opt"><input type="checkbox" id="sq-dify"> 使用 Dify 识别问题（发送问题文本与上轮指标，金额由本地核算）</label>
      <form><input class="input" required maxlength="300" autocomplete="off" aria-label="Square 问题"
        placeholder="例如，最近交易日收了多少钱？"><button class="btn btn-primary">发送</button></form>
    </section>`;
  root.append(panel);
  const find = s => panel.querySelector(s);
  const log = find(".sq-log"), input = find("form input"), location = find("select");
  const form = find("form"), clear = find("[data-clear]");
  for (const id of locations) location.add(new Option(id, id));
  let session, busy = false;
  function line(text, type) {
    const node = document.createElement("div");
    node.className = "sq-" + type;
    node.textContent = text;
    log.append(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }
  function reset() {
    session = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
    log.replaceChildren();
    input.value = "";
    line("这里只查所选门店已同步的 Square 数据。未指定日期时，先查最近交易日，追问沿用上次的日期。库存显示最新快照。", "intro");
    input.focus();
  }
  function time(value) {
    if (!value) return "未知";
    return new Date(value).toISOString().slice(0, 19).replace("T", " ");
  }
  async function ask(query) {
    if (busy || !query) return;
    const current = session;
    busy = true;
    input.value = "";
    line(query, "question");
    const waiting = line("正在核对同步记录…", "answer");
    const controls = panel.querySelectorAll("select, [data-clear], .sq-shortcuts button, form button, #sq-dify");
    controls.forEach(el => el.disabled = true);
    try {
      const res = await api.post(path, {location_id:location.value, session_id:session, query, use_dify:find("#sq-dify").checked});
      if (session !== current) return;
      waiting.textContent = res.answer;
      const via = res.provider === "dify" ? "Dify 识别" : res.fallback_reason ? "已回退至规则" : "本地规则";
      line(via + " · 销售 " + time(res.sales_updated_at) + " · 库存 " + time(res.inventory_updated_at) + " (UTC)", "meta");
    } catch (e) {
      waiting.textContent = e.message || "Square 数据暂不可用，请稍后再试。";
    } finally {
      busy = false;
      controls.forEach(el => el.disabled = false);
      log.scrollTop = log.scrollHeight;
      if (panel.open) input.focus();
    }
  }
  for (const [label, q] of [["最近收款","最近交易日收了多少钱？"],["已退金额","退款了多少？"],
      ["净收款","扣除退款后呢？"],["订单数","成交了多少笔订单？"],["销量","卖出了多少份？"],["当前库存","当前库存还剩多少？"]]) {
    const button = document.createElement("button");
    button.className = "chip";
    button.textContent = label;
    button.onclick = () => ask(q);
    find(".sq-shortcuts").append(button);
  }
  clear.onclick = location.onchange = reset;
  trigger.onclick = () => {panel.showModal(); if (!session) reset(); input.focus();};
  find("[data-close]").onclick = () => panel.close();
  form.onsubmit = e => {e.preventDefault(); ask(input.value.trim());};
}
