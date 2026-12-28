"""只读验收 13B–13H。适用于 2026-12-19 演示库，不调用云端模型。"""
import json
import runpy
import sqlite3

import httpx

from check_dify_metrics import ROOT, verify


def node(filename):
    return runpy.run_path(str(ROOT / "dify" / filename))["main"]


def run(c, key=None):
    verify(c, key)
    db = sqlite3.connect((ROOT / "data/local_workflow.db").as_uri() + "?mode=ro", uri=True)
    try:
        cutoff = db.execute("SELECT max(biz_date) FROM daily_metrics").fetchone()[0]
        if cutoff != "2026-12-19":
            raise RuntimeError("演示数据日期已变化，请更新回归样例。")
        revenue = db.execute("SELECT revenue FROM daily_metrics WHERE store_id=? AND biz_date=?",
                             ("S0145", "2026-12-17")).fetchone()[0]
    finally:
        db.close()
    context = ("ops", "region", "华东", "2026-12-23", cutoff)
    validate = node("02_validate_params.py")
    for op in ("query", "rank", "trend", "compare"):
        intent = "metric_" + op
        p = dict(intent=intent, tasks=[intent], metrics=["revenue"], dimension="store",
                 date_start="2026-12-13" if op in ("compare", "trend") else "2026-12-17",
                 date_end="2026-12-17", rank_by="change", sort="asc", limit=1,
                 permission_conflict=False, need_clarification=False)
        raw = validate(json.dumps(p), "华东区营业额", *context)
        assert raw["status"] == "ok", op
        query = op == "query"
        built = node("13B1_query.py" if query else "13C1_metrics.py")(raw["params"])
        assert built["status"] == "ok" and built.get("endpoint", "query") == op, op
        req = built["request_body"]
        r = c.post("metrics/" + op, json=json.loads(req))
        parse = node("13B3_answer.py" if query else "13C3_answer.py")
        extra = [] if query else [op]
        result = parse(r.status_code, r.text, req, *extra)
        assert result["status"] == "ok", op
        if op == "rank":
            assert result["store_id"] == "S0145"
        print("节点解析通过", op)

    def chain(letter):
        path = ROOT / "tests" / f"test_dify_13{letter}.py"
        result = runpy.run_path(str(path))["chain"](c)
        print("接口和记忆通过", "13" + letter.upper())
        return result

    diag, schedule, (plan, stock), reports, multi = [chain(x) for x in "defgh"]
    assert reports[0][4] == round(revenue, 2)
    assert all(f"{revenue:,.2f}" in s for s in (diag, multi[0]))
    assert all("112 单" in s and "2026-12-24" in s for s in (schedule, plan, multi[0]))
    assert "鲜牛肉|4.35 kg" in stock and "鲜牛肉（kg）|4.35|3.36|1|" in plan
    assert "鲜牛肉|4.35kg|1kg|" in multi[0] and "包装餐盒|527个|90个|" in multi[0]
    print("跨模块核对通过：S0145 营业额、订单预测、鲜牛肉与餐盒备货建议")

    for letter in "BCDEFGH":
        parse = node(f"13{letter}3_answer.py")
        extra = ["rank"] if letter == "C" else (["{}"] if letter == "H" else [])
        for code in (401, 403, 422, 500, 504, 200):
            result = parse(code, "invalid", "{}", *extra)
            assert result["status"] == "error" and result["answer"] and not result.get("store_id")
            assert not result.get("next_memory")
    print("7 个解析节点通过 42 项异常输入检查。HTTP 节点失败分支仍须在 Dify 预览验收。")


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:8013/api/tools/", trust_env=False,
                      follow_redirects=False, timeout=15) as client:
        run(client)
