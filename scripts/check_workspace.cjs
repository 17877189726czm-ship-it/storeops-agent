// Run from repository root with Playwright and Chrome. All traffic stays in TestClient.
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const {spawn} = require("node:child_process");
const assert = require("node:assert/strict");
const lines = require("node:readline");
const monitorTest = process.argv.includes("--monitor");
const recoveryTest = process.argv.includes("--recovery");
const permissionsTest = process.argv.includes("--permissions");
const journeyTest = process.argv.includes("--journey");
const squareTest = process.argv.includes("--square");
const testPassword = (monitorTest || recoveryTest || permissionsTest || journeyTest) ? require("node:crypto").randomBytes(20).toString("hex") : "";
const worker = spawn(process.env.STOREOPS_PYTHON || "python", ["-u","-c",`
import sys, json, base64, runpy, contextlib
out = sys.stdout
with contextlib.redirect_stdout(sys.stderr):
    runpy.run_path("tests/conftest.py")
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app, client=("127.0.0.1", 4400) if ${squareTest ? "True" : "False"} else ("testclient", 50000)) as client:
        import os
        if ${squareTest ? "True" : "False"}:
            from app.database import SessionLocal
            with SessionLocal() as db:
                runpy.run_path("tests/test_square_qa.py")["seed_qa"](db, "LSANDBOXTEST")
        if os.environ.get("STOREOPS_MONITOR_TEST"):
            from app.auth import provision
            from app.config import settings
            from app.database import SessionLocal
            settings.auth_enabled = True
            with SessionLocal() as db:
                provision(db, "testadmin", os.environ["STOREOPS_MONITOR_TEST"], "admin")
                from app.models import Store
                provision(db, "testmanager", os.environ["STOREOPS_MONITOR_TEST"], "manager", "S0001")
                provision(db, "testops", os.environ["STOREOPS_MONITOR_TEST"], "ops", db.get(Store, "S0001").region)
        for line in sys.stdin.buffer:
            req = json.loads(line)
            with contextlib.ExitStack() as stack:
                if req.get("dbDown"):
                    from sqlalchemy.exc import OperationalError
                    from unittest.mock import patch
                    stack.enter_context(patch("sqlalchemy.orm.Session.execute",
                        side_effect=OperationalError("PRIVATE_SQL", {}, RuntimeError("PRIVATE_DB"))))
                r = client.request(req["method"],req["url"],content=req["body"],headers={"content-type":"application/json","authorization":req.get("auth","")})
            print(json.dumps([r.status_code,r.headers.get("content-type"),base64.b64encode(r.content).decode()]), file=out)
`],{stdio:["pipe","pipe","inherit"],env:{...process.env,STOREOPS_MONITOR_TEST:testPassword,PYTHONIOENCODING:"utf-8"}});
const queue=[];
lines.createInterface({input:worker.stdout}).on("line",line=>queue.shift()(JSON.parse(line)));
async function check(browser){
  const page=await browser.newPage({viewport:{width:1366,height:768}});
  const errors=[];
  let fixture, dbDown=false, attempts=0;
  page.on("pageerror",e=>{errors.push(e.message);console.error(e.message)});
  await page.route("**/*",async route=>{
    const req=route.request(), u=new URL(req.url());
    if(u.origin!=="http://store.test") return route.abort();
    const asking = recoveryTest && u.pathname==="/api/qa/ask";
    if(asking) attempts++;
    const [status,contentType,body]=await new Promise(resolve=>{
      queue.push(resolve);
      worker.stdin.write(JSON.stringify({method:req.method(),url:u.pathname+u.search,body:req.postData(),dbDown:asking && dbDown,auth:testPassword ? req.headers().authorization : undefined})+"\n");
    });
    if(status>=400 && !asking) console.error(status,u.pathname);
    if(fixture && u.pathname==="/api/live" && !u.searchParams.has("detail")){
      const data=JSON.parse(Buffer.from(body,"base64").toString());
      if(fixture==="times"){
        const t=data.timing;
        t.enabled=t.demo=true;
        for(const [source,minute,minutes] of [["pos","25",5],["inventory","15",15]]){
          const plan=t.sources[source];
          const stamp=plan.day+"T12:"+minute+":00";
          Object.assign(plan,{oldest:stamp,newest:stamp,running:true,minutes,next_at:t.now.slice(0,10)+"T12:30:00"});
        }
        t.now=t.now.slice(0,10)+"T12:26:00";
        return route.fulfill({json:data});
      }
      const item=data.items[0];
      data.priorities=fixture==="missing"?[{kind:"check_stock"}]:[{
        kind:"low", store_id:item.id, store:item.store, ingredient:item.name, days:0.2, day:item.day
      }];
      return route.fulfill({json:data});
    }
    await route.fulfill({status,contentType,body:Buffer.from(body,"base64")});
  });
  if(squareTest){
    page.setDefaultTimeout(12000);
    await page.goto("http://store.test/#qa",{timeout:60000});
    await page.fill("#qa-input","原来的问题");
    await page.click("#square-open");
    for (const [label,value] of [["最近收款","144.79"],["净收款","124.82"],["已退金额","19.97"],
      ["订单数","6 笔"],["销量","21 份"],["当前库存","462 份"]]) {
      await page.locator("#square-qa").getByRole("button",{name:label,exact:true}).click();
      await page.locator("#square-qa .sq-answer").filter({hasText:value}).first().waitFor();
    }
    assert.equal(await page.locator(".sq-meta").count(),6);
    await page.click("#square-qa [data-clear]");
    assert.equal(await page.locator(".sq-answer").count(),0);
    await page.click("#square-qa [data-close]");
    assert.equal(await page.inputValue("#qa-input"),"原来的问题");
    assert.deepEqual(errors,[]);
    console.log("Square desktop PASS");
    return;
  }
  if(journeyTest){
    await require("./desktop_journey.cjs")(page,testPassword);
    assert.deepEqual(errors,[]);
    return;
  }
  if(permissionsTest){
    page.setDefaultTimeout(12000);
    assert.deepEqual(page.viewportSize(),{width:1366,height:768});
    for (const username of ["testmanager","testops","testadmin"]){
      await page.goto("http://store.test/?case="+username+"#overview");
      await page.fill('[name="username"]',username);
      await page.fill('[name="password"]',testPassword);
      const meta=page.waitForResponse(r=>r.url().endsWith("/api/meta"));
      await page.click("dialog button");
      const data=await (await meta).json();
      await page.waitForSelector("#ov-trend",{state:"attached"});
      if(username==="testadmin"){
        assert.equal(data.stores.length,24);
        await page.locator(".sys-monitor > summary").click();
        await page.getByText("最近请求").waitFor();
        continue;
      }
      assert.equal(await page.locator(".sys-monitor").count(),0);
      assert.equal(await page.locator(".role-btn:enabled,#scope-select:enabled").count(),0);
      assert.equal(data.llm.last_error,"");
      assert.equal(data.wecom.target,"");
      if(username==="testmanager") assert.deepEqual(data.stores.map(s=>s.id),["S0001"]);
      else {
        assert.ok(data.stores.length>0 && data.stores.length<24);
        assert.equal(new Set(data.stores.map(s=>s.region)).size,1);
      }
    }
    assert.deepEqual(errors,[]);
    console.log("PASS desktop permissions: manager, ops, admin");
    return;
  }
  if(recoveryTest){
    page.setDefaultTimeout(12000);
    await page.goto("http://store.test/#qa");
    await page.fill('[name="username"]',"testmanager");
    await page.fill('[name="password"]',testPassword);
    await page.click("dialog button");
    await page.waitForSelector("#qa-input");
    const query="昨天本店营业额是多少";
    async function send(expected){
      const response=page.waitForResponse(r=>r.url().endsWith("/api/qa/ask"));
      await page.click("#qa-send");
      const r=await response;
      assert.equal(r.status(),expected);
      await page.waitForSelector("#qa-send:enabled");
      return r.json();
    }
    await page.fill("#qa-input",query);
    const before=await send(200);
    const amount=before.answer_md.match(/¥[\d,.]+/)[0];
    assert.ok((await page.locator(".msg").last().innerText()).includes(amount));
    dbDown=true;
    await page.fill("#qa-input",query);
    await send(503);
    const failed=await page.locator(".msg").last().innerText();
    assert.match(failed,/数据服务暂时不可用/);
    assert.doesNotMatch(failed,/PRIVATE|¥/);
    assert.equal(attempts,2);
    dbDown=false;
    await page.click("[data-edit]");
    assert.equal(await page.inputValue("#qa-input"),query);
    const after=await send(200);
    assert.ok(after.hit && after.answer_md.includes(amount));
    assert.ok((await page.locator(".msg").last().innerText()).includes(amount));
    await page.fill("#qa-input","S0002昨天营业额");
    await send(403);
    assert.doesNotMatch(await page.locator(".msg").last().innerText(),/¥/);
    assert.equal(attempts,4);
    assert.deepEqual(errors,[]);
    console.log("PASS desktop 1366x768: query, outage, retry, scope");
    return;
  }
  if(monitorTest){
    page.setDefaultTimeout(10000);
    for(const username of ["testadmin","testmanager","testops"]){
      await page.goto("http://store.test/?mode=local&case="+username+"#overview");
      await page.fill('[name="username"]',username);
      await page.fill('[name="password"]',testPassword);
      await page.click("dialog button");
      await page.waitForSelector("#ov-trend",{state:"attached"});
      const panel=page.locator(".sys-monitor");
      if(username!=="testadmin"){
        assert.equal(await panel.count(),0);
        continue;
      }
      await panel.locator("summary").first().click();
      const code=panel.locator("code").first();
      await code.waitFor({state:"attached"});
      const id=await code.textContent();
      assert.match(id,/^[a-f0-9]{32}$/);
      await panel.locator("input").fill(id);
      await panel.getByText("查询",{exact:true}).click();
      await panel.getByText(/查询结果/).waitFor();
      assert.equal(await panel.locator("code").count(),1);
      assert.equal(await code.textContent(),id);
      await page.setViewportSize({width:390,height:844});
      await panel.getByText("刷新全部").click();
      await panel.getByText("最近请求").waitFor();
      assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    }
    assert.deepEqual(errors,[]);
    console.log("PASS monitor");
    return;
  }
  if(process.argv.includes("--scenarios")){
    if (!process.argv.includes("--desktop")) await page.setViewportSize({width:390,height:844});
    await require("./business_scenarios.cjs")(page);
    assert.deepEqual(errors,[]);
    return;
  }
  const start=Date.now();
  await page.goto("http://store.test/?mode=local#qa",{timeout:60000});
  page.setDefaultTimeout(8000);
  const visible=selector=>page.locator(selector).first().waitFor({state:"visible"});
  const click=selector=>page.locator(selector).first().click();
  await visible("[data-live=sales]");
  console.log("sales ready ms",Date.now()-start);
  for(const role of ["ops","manager"]){
    await click("[data-role="+role+"]");
    await visible("[data-live=stock]");
    const nav=await page.locator(".nav>.nav-item").evaluateAll(bs=>bs.map(b=>b.dataset.view));
    assert.deepEqual(nav,["qa","overview",role==="ops"?"diagnosis":"schedule","review"]);
    assert.equal(await page.locator(".msg").count(),0);
    await page.waitForFunction(()=>!document.querySelector(".toast"));
    for(const [width,height] of [[390,844],[1366,768]]){
      await page.setViewportSize({width,height});
      const bounds=await page.evaluate(()=>[document.documentElement.scrollWidth,document.querySelector("#qa-send").getBoundingClientRect().bottom]);
      console.log(role,width,bounds);
      if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-"+role+width+".png"});
      assert.ok(bounds[0]<=width && bounds[1]<=height);
    }
    await page.setViewportSize({width:390,height:844});
    const over=page.locator(".priority-row").filter({hasText:"可能积压"});
    const ingredientTitle=await over.locator("strong").innerText();
    await over.click();
    await visible("#live-results tbody tr");
    const selectedFood=await page.locator("#live-results tbody tr").first().locator("td").nth(1).innerText();
    assert.ok(ingredientTitle.includes(selectedFood));
    assert.equal(await page.inputValue("#risk-filter"),"over");
    assert.ok(await page.locator("#live-results [data-label=日均用量]").count());
    await click("#modal-close-btn");
    if(role==="ops"){
      const pending=page.locator(".priority-row").filter({hasText:"诊断待处理"});
      const label=await pending.locator("strong").innerText();
      await pending.click();
      await visible("#dg-evidence");
      assert.ok((await page.innerText("#dg-focus")).includes(label.split(" · ").at(-1)));
      await click("#dg-back");
      await visible(".priority-row");
    }
    const risk=page.locator(".attention button").first();
    assert.ok(await risk.count(),"Missing risk in seeded inventory");
    {
      const key=await risk.getAttribute("data-live");
      await risk.click();
      assert.equal(await page.inputValue("#risk-filter"),key);
      await visible("#live-results tbody tr");
      const row=page.locator("#live-results tbody tr").last();
      const store=(await row.locator("td").first().innerText()).trim().split(" ").at(-1);
      const ingredient=await row.locator("td").nth(1).innerText();
      await page.fill("#live-search",store);
      await row.locator(".store-task").click();
      await visible(".stock-advice");
      await visible("#sc-generate:enabled");
      if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-stock-"+role+".png"});
      assert.equal(await page.inputValue("#sc-store"),store);
      assert.ok((await page.innerText(".stock-advice")).includes(ingredient));
      console.log(role,store,await page.innerText(".stock-advice"));
      if(role==="ops"){
        await page.selectOption("#sc-store",{index:0});
        assert.equal(await page.locator(".stock-advice").count(),0);
      }
      await click("#sc-back");
      await visible("#live-results tbody tr");
      assert.equal(await page.inputValue("#live-search"),store);
      assert.equal(await page.inputValue("#risk-filter"),key);
      await click("#modal-close-btn");
      await visible("[data-live=sales]");
      console.log(role,key,"filter OK");
    }
    await click("[data-live=sales]");
    await visible("#live-results tbody tr");
    const last=page.locator("#live-results tbody tr").last();
    const selectedStore=(await last.locator("td").first().innerText()).trim().split(" ").at(-1);
    const query=page.waitForRequest(req=>req.url().includes("/api/diagnosis/records?"));
    await last.locator(".store-task").click();
    const params=new URL((await query).url()).searchParams;
    assert.equal(params.get("store_id"),selectedStore);
    assert.equal(params.get("date"),await page.inputValue("#dg-date"));
    await visible("#dg-records-table :is(.table-empty,table)");
    if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-diagnosis-"+role+".png"});
    if(await page.locator("#dg-evidence").count()){
      await click("#dg-evidence");
      await visible("#modal .modal-body");
      await click("#modal-close-btn");
    } else assert.match(await page.innerText("#dg-focus"),/暂无/);
    await click("#dg-back");
    await visible("#live-results tbody tr");
    await click("#modal-close-btn");
    await page.setViewportSize({width:1366,height:768});
    await visible(".prompt-card");
    await click(".prompt-card");
    await visible(".msg-text");
    console.log(role,(await page.locator(".msg-text").first().innerText()).slice(0,90));
    assert.equal(await page.evaluate(()=>!!State.qaThread.at(-1).res?.hit),true);
    await click("#toggle-board");
    await visible("[data-live=sales]");
    await click("#toggle-board");
    await page.fill("#qa-input","那前天呢？");
    await click("#qa-send");
    await visible(".msg-assistant:last-child .msg-text");
    assert.equal(await page.locator(".msg-assistant .msg-text").count(),2);
    assert.match(await page.evaluate(()=>State.qaThread.at(-1).res.answer_md),/前天/);
    assert.equal(await page.evaluate(()=>State.qaThread[1].res.intent===State.qaThread[3].res.intent),true);
    for(const i of [1,2,3]){
      await click("#new-chat");
      await page.locator(".prompt-card").nth(i).click();
      await visible(".msg-text");
      const reply=await page.evaluate(()=>State.qaThread.at(-1).res);
      assert.ok(reply?.hit,role+" shortcut "+i);
      console.log(role,i,reply.answer_md.split("\n")[0]);
    }
    assert.equal(await page.evaluate(()=>!!State.qaThread.at(-1).res?.hit),true);
  }
  await click("#show-context");
  await page.selectOption("#qa-engine","standard");
  await visible(".prompt-card");
  await click(".prompt-card");
  await visible(".msg-text");
  assert.ok(await page.evaluate(()=>State.qaThread.at(-1).res?.hit));
  await click("[data-view=schedule]");
  await visible("#sc-store");
  await click("[data-view=qa]");
  await visible(".msg-text");
  await click("[data-role=ops]");
  await click("[data-view=diagnosis]");
  await visible("#dg-rules-toggle");
  // Verify navigation only; stock amounts in these two UI fixtures are synthetic.
  fixture="low";
  await click("[data-view=qa]");
  await visible(".priority-row");
  await click(".priority-row");
  await visible(".stock-advice");
  fixture="missing";
  await click("#sc-back");
  await visible(".priority-row");
  assert.match(await page.innerText(".priority-row"),/先核对库存/);
  assert.equal(await page.locator(".attention button").count(),0);
  await click(".priority-row");
  await visible("#risk-filter");
  await click("#modal-close-btn");
  fixture=null;
  await click("[data-role=manager]");
  await page.setViewportSize({width:390,height:844});
  await click("#follow-open");
  await visible(".follow-entry");
  await page.waitForFunction(()=>!document.querySelector(".toast"));
  if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-pending.png"});
  await click("[data-log-action]");
  await click("#follow-submit");
  await visible(".follow-error:not(:empty)");
  const action="盘点后已调整领料量（测试）";
  await page.fill("#follow-note",action);
  await click("#follow-submit");
  await visible(".follow-outcome");
  assert.match(await page.innerText(".follow-outcome"),/等待/);
  assert.ok((await page.innerText("#follow-list")).includes(action));
  await page.waitForFunction(()=>!document.querySelector(".toast"));
  if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-followed.png"});
  await click("#modal-close-btn");
  await page.reload();
  await click("[data-role=manager]");
  await click("#follow-open");
  await click(".follow-tabs button:nth-child(2)");
  await visible(".follow-outcome");
  assert.ok((await page.innerText("#follow-list")).includes(action));
  await click("#modal-close-btn");
  const clockText=()=>page.locator(".live-time").allInnerTexts();
  const times=await clockText();
  assert.equal(times.length,2);
  for (const line of times) assert.match(line,/本地更新 .*\d\d:\d\d/);
  fixture="times";
  await click("[data-live=reload]");
  await visible(".live-time:has-text('12:25')");
  const [sales,inventory]=await clockText();
  assert.match(sales,/12:25.*\s+每 5 分钟 · 下次 12:30/);
  assert.match(inventory,/12:15.*\s+每 15 分钟 · 下次 12:30/);
  if(process.env.TEMP) await page.screenshot({animations:"disabled",path:process.env.TEMP+"/storeops-times.png"});
  assert.deepEqual(errors,[]);
  console.log("PASS");
}
(async()=>{
  let browser;
  try{browser=await chromium.launch({channel:"chrome"});await check(browser)}
  finally{worker.stdin.end();await browser?.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
