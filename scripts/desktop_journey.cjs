// Run via node scripts/check_workspace.cjs --journey. Temporary authenticated accounts only.
const assert = require("node:assert/strict");

module.exports = async function desktopJourney(page, password) {
  page.setDefaultTimeout(12000);
  assert.deepEqual(page.viewportSize(), {width:1366,height:768});
  for (const role of ["manager","ops"]) {
    await page.goto("http://store.test/?case=journey-"+role+"#qa");
    await page.fill('[name="username"]',"test"+role);
    await page.fill('[name="password"]', password);
    await page.click("dialog button");
    await page.waitForSelector("#qa-input");
    const meta = await page.locator("#qa-engine").inputValue();
    assert.equal(meta,"standard");
    let sid;
    const capture = async name => {
      if (!process.argv.includes("--showcase")) return;
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(900);
      await page.screenshot({path:"docs/"+name+".png", animations:"disabled"});
    };
    await page.waitForSelector("[data-live=sales] strong");
    if (role === "manager") await capture("desktop-manager");
    async function ask(query, expected) {
      const reply = page.waitForResponse(r=>r.url().endsWith("/api/qa/ask"));
      await page.fill("#qa-input",query);
      await page.click("#qa-send");
      const response = await reply;
      assert.equal(response.status(),200);
      const result = await response.json();
      await page.waitForSelector("#qa-send:enabled");
      assert.equal(result.hit,true,query);
      sid ??= result.session_id;
      assert.equal(result.session_id,sid);
      assert.equal(result.parsed.tasks?.[0] || result.intent,expected,query);
      const visible = await page.locator(".msg").last().innerText();
      assert.ok(visible.trim().length>10);
      if (role === "ops" && expected === "rank") await capture("desktop-ranking");
      if (role === "ops" && expected === "diagnosis") await capture("desktop-diagnosis");
      return {result,visible};
    }
    const ops = role==="ops";
    const first = ops ? await ask("昨天哪家店营业额下降最多？","rank")
                      : await ask("昨天本店营业额是多少","metric_query");
    const store = ops ? first.result.parsed.selected_store : "S0001";
    const amount = first.result.answer_md.match(/¥[\d,.]+/)[0];
    assert.ok(first.visible.includes(amount));
    const day = first.result.parsed.date_range.end;
    const diagnosis = await ask(ops ? "为什么下降？":"昨天本店有哪些异常？",ops?"diagnosis":"diagnose");
    assert.ok(diagnosis.visible.includes(amount) && diagnosis.visible.includes(day));
    const stock = await ask("这家店的库存情况怎么样？","inventory");
    assert.ok(stock.visible.includes("库存"));
    const staffing = await ask("明天应该怎么安排人员？","schedule");
    assert.ok(staffing.visible.includes("建议采购") && staffing.visible.includes("在岗"));
    const report = await ask("帮我生成一份经营复盘","review");
    assert.ok(report.visible.includes(day) && report.visible.includes(amount));
    assert.ok(report.visible.includes("覆盖门店：1 家"));
    for (const turn of [diagnosis,stock,staffing,report]) {
      if (turn.result.parsed.tasks) assert.equal(turn.result.parsed.selected_store,store);
    }
    if (ops) {
      const region = await ask("帮我生成整个区域的经营复盘","review");
      assert.ok(!region.result.parsed.selected_store && region.visible.includes("区域日报"));
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    console.log("PASS desktop journey",role,store,day,amount);
  }
};
