function mountMonitoring(root) {
  if (!loginToken || limitedAccount) return;
  const panel = document.createElement("details");
  panel.className = "panel sys-monitor";
  panel.innerHTML = `
    <summary>运行监控 · 仅管理员可见</summary>
    <div class="panel-body">
      <p>当前服务进程最近 1000 次 API 请求，重启后重新统计。费用只统计已知样本。</p>
      <form><input aria-label="请求编号" placeholder="输入 32 位请求编号" pattern="[a-f0-9]{32}" maxlength="32">
        <button class="btn btn-sm">查询</button>
        <button class="btn btn-sm" type="reset">刷新全部</button></form>
      <div aria-live="polite"></div>
    </div>`;
  root.append(panel);
  const target = panel.querySelector("[aria-live]");
  const form = panel.querySelector("form");
  const input = form.querySelector("input");
  const pct = n => n == null ? "暂无样本" : n + "%";
  const ms = n => n == null ? "—" : n + " ms";
  const tile = (title, value, hint) => `<div><span>${escapeHtml(title)}</span>
    <strong>${escapeHtml(value)}</strong><small>${escapeHtml(hint)}</small></div>`;
  function trace(r) {
    const tags = [r.error, r.fallback, r.outcome, r.cache_error].filter(Boolean);
    const labels = {parse_ms:"解析", lookup_ms:"查询", data_ready_ms:"数据就绪", first_text_ms:"首段文字",
      narrative_ms:"解读", context:"上下文", rules:"规则", execution:"执行"};
    const timings = Object.entries(r.timings || {}).map(([key, n]) => labels[key] + " " + ms(n));
    const calls = r.calls.map(c => [c.provider, c.step, ms(c.ms), c.ok ? "成功" : c.error,
      c.http_status, c.tokens == null ? "" : c.tokens + " tokens"].filter(Boolean).join(" · "));
    return `<details><summary>${escapeHtml([new Date(r.utc).toLocaleString(), r.route, r.status,
      ms(r.ms), ...tags].join(" · "))}</summary>
      <code>${escapeHtml(r.id)}</code> ${r.log_id ? "问答记录 #" + escapeHtml(r.log_id) : ""}
      <div>${escapeHtml(timings.join(" · "))}</div>
      <div>Redis 命中 ${r.redis.hits}/${r.redis.reads} · 内存命中 ${r.memory.hits}/${r.memory.reads}</div>
      ${calls.map(line => "<div>" + escapeHtml(line) + "</div>").join("")}</details>`;
  }
  let version = 0;
  async function load(id) {
    const current = ++version;
    target.textContent = "正在读取…";
    try {
      const d = await api.get("/api/admin/monitoring" + (id ? "?trace_id=" + encodeURIComponent(id) : ""));
      if (current !== version) return;
      const cards = [
        tile("请求 P95", ms(d.requests.p95_ms), d.requests.count + " 次 · 失败 " + d.failed + " · 4xx " + d.rejected),
        tile("问答降级率", pct(d.fallback_pct), d.fallback + " / " + d.qa + " 条已记录问答"),
        ...Object.entries(d.models).map(([name, m]) => tile(name + " 调用成功率", pct(m.success_pct),
          m.success + "/" + m.count + " · 平均 " + ms(m.avg_ms) + " · P95 " + ms(m.p95_ms))),
        ...Object.entries(d.caches).map(([name, c]) => tile((name === "redis" ? "Redis" : "内存") + " 命中率",
          pct(c.hit_pct), c.hits + " / " + c.reads + " 次读取")),
        tile("Token 用量", d.token_samples ? d.tokens : "—", "覆盖 " + d.token_samples + "/" + d.calls + " 次调用"),
        tile("上游返回费用", [d.cny == null ? "" : "¥" + d.cny, d.usd == null ? "" : "$" + d.usd].filter(Boolean).join(" · ") || "—",
          "覆盖 " + d.price_samples + "/" + d.calls + " 次调用"),
        tile("千问估算费用", d.estimated_cny == null ? "—" : "¥" + d.estimated_cny, d.estimate_samples + " 次，按配置单价估算")
      ];
      target.innerHTML = `<p>缓存正在使用 ${d.backend === "redis" ? "Redis" : "本地内存"}
        ${d.redis_error ? " · Redis 异常 " + escapeHtml(d.redis_error) : d.redis_configured ? "" : " · 未配置 Redis"}</p>
        <div class="monitor-cards">${cards.join("")}</div>
        ${id ? "" : "<h4>最近异常与降级</h4>" + (d.alerts.map(trace).join("") || "暂无异常")}
        <h4>${id ? "查询结果 · 上方指标仍为全窗口统计" : "最近请求"}</h4>
        ${d.traces.map(trace).join("") || "当前窗口中没有记录"}`;
    } catch {
      if (current === version) target.textContent = "监控数据暂时不可用，请刷新重试。";
    }
  }
  panel.ontoggle = () => { if (panel.open && form.checkValidity()) load(input.value); };
  form.onsubmit = e => { e.preventDefault(); load(input.value); };
  form.onreset = () => load("");
}
