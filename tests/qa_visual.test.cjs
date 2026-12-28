// node --test tests/qa_visual.test.cjs · 无浏览器，使用项目内置 ECharts
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const echarts = require("../static/vendor/echarts.min.js");
const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../static/js/qa-visual.js"), "utf8"),context);
const visual = {
  dates:["2026-12-15","2026-12-16","2026-12-17"], reference:"同星期基线",
  metrics:[
    {label:"营业额",unit:"元",value:5682.49,baseline:6015.68,values:[4982,null,5682.49]},
    {label:"客流",unit:"人",value:176,baseline:180,values:[150,null,176]}
  ]
};
for (const width of [300,760]) {
  test("对比、趋势、切换指标与缺测 · "+width, () => {
    const chart = echarts.init(null,null,{renderer:"svg",ssr:true,width,height:235});
    try {
      const compare = context.qaPlot(visual,0,false);
      chart.setOption(compare,true);
      const bars = chart.renderToSVGString();
      assert.match(bars,/同星期基线/);
      assert.match(bars,/5,?682\.49/);
      assert.match(bars,/6,?015\.68/);
      chart.setOption(context.qaPlot(visual,1,true),true);
      const trend = chart.renderToSVGString();
      assert.match(trend,/12-17/);
      assert.doesNotMatch(trend,/NaN|Infinity|同星期基线/);
      assert.equal(chart.getOption().series.length,1);
      assert.equal(chart.getOption().series[0].data[1],null);
      assert.equal(chart.getOption().series[0].data[2],176);
    } finally { chart.dispose(); }
  });
}

test("明细整行、卡片、趋势点与诊断日期联动", () => {
  let plot, onPoint;
  const canvas = {setAttribute(){},scrollIntoView(){}};
  const point = {querySelector:()=>({})};
  const nodes = {".qv-chart":canvas, ".qv-point":point, "select":{}, "details":{}};
  const el = {querySelector:s=>nodes[s] || {}, querySelectorAll:()=>[], contains:()=>true};
  context.escapeHtml = String;
  context.initChart = (_,option)=>{
    plot=option;
    return {setOption:o=>{plot=o;}, on:(_,fn)=>{onPoint=fn;}};
  };
  const msg = {res:{visual:{...visual,store:"S0145",period:"2026-12-17",trend:false},
    table:{columns:[],rows:visual.metrics.map(m=>({metric:m.label,value:m.value,baseline:m.baseline,change:"—"}))}}};
  context.mountQaVisual(el,msg);
  assert.match(el.innerHTML,/tr data-row="1"/);
  const click = dataset => el.onclick({target:{closest:selector=>
    Object.keys(dataset).some(k=>selector.includes("[data-"+k+"]")) ? {dataset,closest:()=>null} : null}});
  click({row:"1"});
  assert.equal(plot.series[0].data[1],176);
  click({metric:"0"});
  assert.equal(plot.series[0].data[1],5682.49);
  click({view:"trend"});
  assert.equal(plot.series[0].type,"line");
  onPoint({componentType:"series",dataIndex:0});
  assert.match(point.innerHTML,/诊断S0145在2026-12-15的营业额异常/);
  assert.equal(msg.plot.day,0);
  msg.res.visual.dates = Array.from({length:7},(_,i)=>"2026-12-"+(11+i));
  msg.res.visual.metrics = visual.metrics.map(m=>({...m,values:[1,2,3,4,...m.values]}));
  context.mountQaVisual(el,msg);
  onPoint({componentType:"series",dataIndex:3});
  assert.match(point.innerHTML,/诊断S0145在2026-12-14的营业额异常/);
  assert.match(point.innerHTML,/查询S0145从2026-12-11至2026-12-17的营业额趋势/);
  click({row:"1"});
  assert.match(point.innerHTML,/查询S0145从2026-12-11至2026-12-17的客流趋势/);
  msg.res.visual.period="2026-12-11 至 2026-12-17";
  context.mountQaVisual(el,msg);
  assert.doesNotMatch(point.innerHTML,/追问/);
});
