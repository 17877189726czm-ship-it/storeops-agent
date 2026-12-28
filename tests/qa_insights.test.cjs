const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ctx = {escapeHtml:String,toast:()=>{}};
vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-insights.js"),"utf8"),ctx);

test("复测统计区分无样本和零通过，数字按原因及状态下钻",()=>{
  const rows=[{reason:"合计",total:2,pending:1,passed:0,failed:1,coverage_pct:50,pass_pct:0},
    {reason:"日期错误",total:1,pending:1,passed:0,failed:0,coverage_pct:0,pass_pct:null}];
  const html=ctx.retestTable(rows);
  assert.match(html,/50%<\/td><td>0%/);
  assert.match(html,/0%<\/td><td>—/);
  assert.doesNotMatch(html,/data-kind="passed"/);
  const filter={},status={},panel={open:false,scrollIntoView(){},querySelector:s=>s==="select"?filter:status};
  const matrix={};
  ctx.bindMissReview({querySelector:s=>s===".qi-review"?panel:matrix},7,null,rows);
  matrix.onclick({target:{closest:()=>({dataset:{drill:"1",kind:"pending"}})}});
  assert.equal(filter.value,"日期错误");
  assert.equal(status.value,"pending");
  assert.equal(panel.open,true);
});

test("复测状态、固定日期与原文入口独立展示",()=>{
  const item={time:"12:00",reason:"日期错误",query:"查询本店营业额",excerpt:"结果",retest:"pending"};
  const html=()=>ctx.missPage({items:[item]},false);
  assert.doesNotMatch(html(),/按原日期填入|撤销复测/);
  Object.assign(item,{dated_query:"查询S0145在2026-12-17的营业额",retest:"passed"});
  for(const s of [item.dated_query,"按原日期填入","填入原问题","撤销复测","仍未解决"]) assert.ok(html().includes(s));
  assert.doesNotMatch(html(),/data-result="passed"/);
  assert.equal(ctx.retestSummary({pending:1,passed:2,failed:3}),"待复测 1 · 复测通过 2 · 仍未解决 3");
});

test("已有草稿时常驻提示，返回后原文和换行不变，不发送",()=>{
  const events=[];
  const local={State:{qaBusy:false},closeModal:()=>events.push("close")};
  vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-insights.js"),"utf8"),local);
  const label={},back={};
  const warning={hidden:true,querySelector:s=>s==="span"?label:back,
    scrollIntoView:()=>events.push("visible")};
  const input={value:"",focus:()=>events.push("focus")};
  for(const draft of ["测试草稿","  测试\n草稿  ","  "]){
    input.value=draft;
    events.length=0;
    local.fillMissDraft(input,"查询S0145营业额",warning);
    assert.equal(warning.hidden,false);
    assert.match(label.textContent,/请先处理当前草稿/);
    assert.deepEqual(events,["visible"]);
    back.onclick();
    assert.deepEqual(events,["visible","close","focus"]);
    assert.equal(input.value,draft);
  }
});

test("复查摘要转义，填入不发送且保留已有草稿",()=>{
  const local={escapeHtml:s=>s.replaceAll("<","&lt;"), State:{qaBusy:false},
    toast:()=>{},closeModal:()=>{},Event:class { constructor(type){this.type=type;} }};
  vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-insights.js"),"utf8"),local);
  const html=local.missPage({items:[{time:"12:00",reason:"日期错误",resolved_day:"2026-12-17",
    query:"<script>",excerpt:"<img>"}],before:5}, true);
  assert.doesNotMatch(html,/<script>|<img>/);
  for(const s of ["上一页","下一页","填入原问题","2026-12-17"]) assert.ok(html.includes(s));
  const events=[];
  const input={value:"草稿",dispatchEvent:e=>events.push(e.type),focus:()=>events.push("focus")};
  local.fillMissDraft(input,"营业额");
  assert.equal(input.value,"草稿");
  input.value="";
  local.State.qaBusy=true;
  local.fillMissDraft(input,"营业额");
  assert.equal(input.value,"");
  local.State.qaBusy=false;
  local.fillMissDraft(input,"营业额");
  assert.equal(input.value,"营业额");
  assert.deepEqual(events,["input","focus"]);
});

test("未命中原因可选、可清除，改为命中后隐藏",async()=>{
  const res={mode:"chatflow",session_id:"s",log_id:8,assessable:true,assessment:"miss"};
  ctx.State={qaThread:[{res}]};
  ctx.api={post:async(_,body)=>body};
  const box={isConnected:true};
  const btn={dataset:{idx:"0",assess:"miss",reason:"日期错误"},closest:()=>box};
  await ctx.saveAssessment(btn);
  assert.match(box.outerHTML,/data-reason="日期错误" aria-pressed="true"/);
  assert.match(box.outerHTML,/清除原因/);
  delete btn.dataset.reason;
  await ctx.saveAssessment(btn);
  assert.doesNotMatch(box.outerHTML,/清除原因/);
  btn.dataset.assess="hit";
  await ctx.saveAssessment(btn);
  assert.doesNotMatch(box.outerHTML,/未命中原因/);
  const html=ctx.insightBody({store:"S0145",start:"a",end:"b",daily:[],kinds:[],
    total:{miss:3,reasons:{"日期错误":1,"其他":2,"未填写":0}}});
  assert.ok(html.indexOf("其他")>=0 && html.indexOf("其他")<html.indexOf("日期错误"));
  assert.doesNotMatch(html,/未填写/);
});

test("空样本与零命中分开，展示采纳率和时延",()=>{
  const total={replies:0,fallbacks:0,hit:0,miss:0,adopt:0,decline:0,up:0,down:0};
  const data={store:"S0145",start:"2026-12-12",end:"2026-12-12",total,daily:[],kinds:[]};
  assert.match(ctx.insightBody(data),/暂无云端回复/);
  Object.assign(total,{replies:2,miss:1,hit_pct:0,adoption_pct:50,adopt:1,decline:1,p95_ms:5280});
  const html=ctx.insightBody(data);
  assert.match(html,/问数命中率<\/span><b>0%/);
  assert.match(html,/50%/);
  assert.match(html,/5\.28 秒/);
  assert.doesNotMatch(html,/NaN|undefined/);
});
test("问数核对、撤销与异常回复限制",async()=>{
  const res={mode:"chatflow",session_id:"s",log_id:9,assessable:true};
  assert.equal(ctx.assessmentHtml({...res,assessable:false},0),"");
  assert.doesNotMatch(ctx.assessmentHtml({...res,fallback:true},0),/data-assess="hit"/);
  ctx.State={qaThread:[{res}]};
  let calls=0;
  ctx.api={post:async(url,body)=>{
    calls++;
    assert.equal(url,"/api/workflows/chatflow/9/assessment");
    assert.equal(body.session_id,"s");
    return {result:body.result==="clear"?null:body.result};
  }};
  const box={isConnected:true};
  const btn={dataset:{idx:"0",assess:"hit"},closest:()=>box};
  await ctx.saveAssessment(btn);
  assert.match(box.outerHTML,/撤销标记/);
  btn.dataset.assess="clear";
  await ctx.saveAssessment(btn);
  assert.equal(calls,2);
  assert.doesNotMatch(box.outerHTML,/撤销标记/);
});

test("云端用量缺报和零值分开显示",()=>{
  const total={replies:2,fallbacks:0,hit:0,miss:0,adopt:0,decline:0,up:0,down:0};
  const data={store:"S0145",total,daily:[],kinds:[]};
  assert.match(ctx.insightBody(data),/Token 暂无数据/);
  Object.assign(total,{tokens:0,token_samples:1,costs:{USD:{amount:"0.002",samples:1}}});
  assert.match(ctx.insightBody(data),/Token 0（1\/2 条）.*0.002 USD/);
});

test("最长耗时摘要区分小样本、缺报与零值",()=>{
  const report={store:"S0145",total:{replies:12},daily:[],kinds:[],slowest:[
    {at:"2026-12-27 23:21:50",ms:29930,continued:true,fallback:true,tokens:0},
    {at:"2026-12-26 10:00:00",ms:8200,continued:false,fallback:false,tokens:null}]};
  const html=ctx.insightBody(report);
  assert.match(html,/P95 等于最大值/);
  assert.match(html,/29\.93 秒[\s\S]*追问[\s\S]*是<\/td><td>0<\/td>/);
  assert.match(html,/新对话[\s\S]*否<\/td><td>—<\/td>/);
  report.total.replies=20;
  assert.doesNotMatch(ctx.insightBody(report),/P95 等于最大值/);
  report.slowest=[];
  assert.doesNotMatch(ctx.insightBody(report),/查看耗时最长/);
});
