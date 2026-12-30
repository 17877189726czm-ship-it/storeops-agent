const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../static/js/core.js"), "utf8");
const read = vm.runInNewContext(source.slice(source.indexOf("async function readQaStream"), source.indexOf("const api =")) + "\nreadQaStream", {TextDecoderStream});

function bytes(text) {
  return new Response(new ReadableStream({
    start(ctrl) {
      for (const b of Buffer.from(text)) ctrl.enqueue(Uint8Array.of(b));
      ctrl.close();
    }
  }));
}
test("分片跨越汉字或换行后仍先显示数据再返回解读", async () => {
  const seen = [];
  const data = await read(bytes('{"preview":"本店营业额 38 元"}\n{"result":{"log_id":8,"answer_md":"最终解读"}}\n'), value => seen.push(value));
  assert.deepEqual(seen, ["本店营业额 38 元"]);
  assert.equal(data.answer_md, "最终解读");
});
test("模型文字在完成事件前逐段到达", async () => {
  const events = [{preview:"营业额"}, {delta:"先核对"}, {delta:"客流。"}, {result:{log_id:9}}];
  const seen = [];
  await read(bytes(events.map(e=>JSON.stringify(e)+"\n").join("")), (value,delta)=>seen.push(value ?? delta));
  assert.deepEqual(seen, ["营业额","先核对","客流。"]);
});
test("预览后断流不能报告成功", async () => {
  await assert.rejects(read(bytes('{"preview":"营业额"}\n'), () => {}), /中断/);
});
