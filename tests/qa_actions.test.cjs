const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
function setup() {
  const res={mode:"chatflow",advice:{kind:"排班建议",day:"2026-12-24"},session_id:"s",log_id:10};
  const ctx={State:{qaThread:[{res}]},escapeHtml:String,toast:()=>{},api:{}};
  vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-actions.js"),"utf8"),ctx);
  return {ctx,res};
}
test("云端服务异常提示只提供手动重试，不影响权限拒绝、正常回答或本地问数", ()=>{
  const {ctx}=setup();
  const failure="经营服务暂时无法完成请求。请稍后带上门店或区域及日期重试。若持续失败，请联系管理员。";
  const state=ctx.qaReplyState({mode:"chatflow",answer_md:failure});
  assert.equal(state.error,failure);
  assert.equal(state.retry,true);
  assert.equal(state.res,undefined);
  for (const [mode,answer_md] of [["chatflow","暂无访问权限"],["chatflow","说明："+failure],["rule",failure]]) {
    const original={mode,answer_md};
    assert.equal(ctx.qaReplyState(original).res,original);
  }
});

test("建议处理独立于评价，防止连续点击和失败误报", async()=>{
  const {ctx,res}=setup();
  assert.equal(ctx.decisionHtml({mode:"chatflow"},0),"");
  const box={setAttribute(){}};
  const btn={dataset:{idx:"0",choice:"adopt"},closest:()=>box};
  let requests=0;
  ctx.api.post=async (url,body)=>{
    requests++;
    assert.equal(url,"/api/workflows/chatflow/10/decision");
    assert.equal(body.session_id,"s");
    return {decision:"adopt",label:"已采纳"};
  };
  await Promise.all([ctx.saveChoice(btn),ctx.saveChoice(btn)]);
  assert.equal(requests,1);
  assert.match(box.outerHTML,/撤销记录/);
  assert.equal(res.feedback,undefined);
  ctx.api.post=async()=>{throw new Error("network");};
  btn.dataset.choice="undo";
  await ctx.saveChoice(btn);
  assert.equal(res.decision.decision,"adopt");
  assert.equal(res.saving,false);
});
test("会话报告只上传当前会话编号，空会话不下载", async()=>{
  const {ctx}=setup();
  const report={}, history={},tools={querySelector:s=>s==="[data-history]"?history:report};
  ctx.bindChatflowTools({querySelector:()=>tools});
  ctx.State.qaSessionId="s";
  let sent=[];
  ctx.downloadFile=async(url,opts)=>{sent.push([url,JSON.stringify(opts.body)]);};
  await report.onclick();
  ctx.State.qaThread=[];
  await report.onclick();
  assert.deepEqual(sent,[["/api/workflows/chatflow/report",'{"session_id":"s"}']]);
});

test("19B 仅明确未发送时允许快捷重试，会话失效提供新对话入口",()=>{
  const {ctx}=setup();
  for(const status of [403,409,429,500,502,504,undefined]){
    const failure=ctx.qaFailureState({status,message:"test"},true);
    assert.equal(failure.retry,false);
    assert.equal(failure.restart,status===409);
  }
  assert.equal(ctx.qaFailureState({status:504,safeRetry:true},true).retry,true);
  assert.equal(ctx.qaFailureState({status:504,safeRetry:true},false).retry,false);
});

test("19B 云端请求覆盖读取正文超时，未重放 POST，不限制本地请求",async()=>{
  const calls=[];
  const ctx={document:{addEventListener(){}},AbortSignal:{timeout(ms){return {ms,aborted:false}}},
    fetch:async(path,opts)=>{
      calls.push(opts);
      return {ok:true,headers:{get:()=>"application/json"},json:async()=>{
        if(opts.signal){opts.signal.aborted=true;throw Error("secret");}
        return {ok:true};
      }};
    }};
  vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/core.js"),"utf8")+
    "\nState.chatflowWaitMs=55000;this.client=api",ctx);
  await assert.rejects(ctx.client.post("/api/workflows/chatflow",{}),/等待回复超时/);
  assert.equal(calls.length,1);
  assert.equal(calls[0].signal.ms,55000);
  assert.equal((await ctx.client.post("/api/qa/ask",{})).ok,true);
  assert.equal(calls[1].signal,undefined);
});
