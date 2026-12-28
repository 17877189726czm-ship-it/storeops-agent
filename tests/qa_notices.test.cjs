const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
function setup(ctx) {
  ctx.escapeHtml=s=>String(s).replaceAll("<","&lt;");
  vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-notices.js"),"utf8"),ctx);
  return ctx;
}
test("通知按状态提供取消、确认或拒绝，并转义摘要",()=>{
  const ctx=setup({});
  const msg={id:1,content:"标题\n<img>",mode:"simulate",attempts:1,state:"queued"};
  const card=()=>ctx.noticeCard(msg);
  assert.match(card(),/取消任务/);
  assert.doesNotMatch(card(),/<img>|确认采纳/);
  msg.state="simulated";
  assert.match(card(),/本机模拟.*确认采纳.*拒绝建议/s);
  msg.state="failed";
  assert.doesNotMatch(card(),/确认采纳|取消任务/);
});
test("预览不发送，确认只携带模式、延时与会话号",async()=>{
  const calls=[], submit={isConnected:false}, btn={dataset:{notice:"0"},isConnected:true};
  const ctx=setup({State:{qaThread:[{res:{advice:{},log_id:1,session_id:"s"}}]},
    api:{post:async(path,data)=>{calls.push({...data});return {content:"正文",mode:"simulate"};}},
    openModal:({body})=>{assert.match(body,/确认模拟推送/);return {querySelector:s=>s==="select"?{value:"5"}:submit};},
    toast:()=>{}});
  await ctx.previewNotice(btn);
  assert.deepEqual(calls,[{session_id:"s"}]);
  await submit.onclick();
  assert.deepEqual(calls[1],{session_id:"s",mode:"simulate",delay:5});
});
