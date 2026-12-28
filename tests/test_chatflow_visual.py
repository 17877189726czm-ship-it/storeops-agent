"""15B 使用实际 Dify 代码节点生成回复，离线验证回传。"""
import json
import runpy
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import chatflow
from app.services.chatflow_visual import enrich, NOTICE
from app.services.tool_executor import execute, Params
from test_chatflow import connected, PATH


def test_short_metric_dates(client, db, latest_date, connected, monkeypatch):
    earlier = latest_date - timedelta(days=2)
    answer, _ = sample(db, earlier, "query")
    headers = connected[0]("S0001")
    calls = []
    def invoke(body):
        calls.append(body["query"])
        return answer, str(uuid4())
    monkeypatch.setattr(chatflow, "invoke", invoke)
    def ask(query, sid="dates"):
        return client.post(PATH, headers=headers, json=dict(query=query, session_id=sid)).json()["parsed"]
    assert ask(f"查询S0001在{earlier}的营业额")["expanded"] is False
    assert ask("本店客流是多少？")["date_source"] == "history"
    assert calls[-1] == f"查询S0001在{earlier}的客流"
    assert ask("查询S0001营业额", "fresh")["date_source"] == "data_end"
    assert calls[-1] == f"查询S0001在{latest_date}的营业额"


def test_short_metric_scope():
    assert chatflow.undated_metric("查询S0145营业额", "S0145") == "营业额"
    for q in ("查询S0146营业额", "昨天营业额", "七天营业额趋势", "营业额对比", "诊断营业额", "营业额口径"):
        assert chatflow.undated_metric(q, "S0145") is None


def sample(db, day, mode, keys=None):
    tool, node = {"query": ("metrics/query", "13B3"), "diagnosis": ("diagnosis", "13D3"),
                  "trend": ("metrics/trend", "13C3"), "compare": ("metrics/compare", "13C3")}[mode]
    start = day - timedelta(days=6) if mode in ("trend", "compare") else day
    params = Params(store_id="S0001", date=day, start_date=start, metrics=keys or ["revenue"])
    result = execute(db, tool, params, {"type":"store", "value":"S0001"})
    fn = runpy.run_path(str(Path(__file__).parents[1] / "dify" / f"{node}_answer.py"))["main"]
    response = fn(200, json.dumps({"success":True, "data":result}, default=str),
                  params.model_dump_json(), **({"endpoint":mode} if node=="13C3" else {}))
    assert response["status"] == "ok"
    title = {"query": "## 📊 门店经营数据查询", "diagnosis": "# 📊 门店经营诊断报告"}.get(mode, "📊 经营指标分析")
    return title + "\n\n" + response["answer"], dict(scope_type="store",scope_value="S0001",data_end=str(day))


@pytest.mark.parametrize("mode", ["query", "diagnosis", "trend", "compare"])
def test_cards_and_drill(client, db, latest_date, connected, monkeypatch, mode):
    answer, _ = sample(db, latest_date, mode, ["traffic","revenue"])
    login, _ = connected
    headers = login("S0001")
    monkeypatch.setattr(chatflow, "invoke", lambda body: (answer, str(uuid4())))
    res = client.post(PATH, headers=headers, json={"query":"查询本店经营情况"}).json()
    assert res["answer_md"] == answer
    v = res["visual"]
    assert v["store"] == "S0001" and len(v["metrics"]) == len(res["table"]["rows"]) == 7
    assert v["dates"][-1] == str(latest_date) and len(v["dates"]) == 7
    assert v["trend"] == (mode == "trend")
    assert all("S0001" in s["query"] for s in res["suggestions"])
    rev = next(m for m in v["metrics"] if m["key"] == "revenue")
    assert rev["baseline"] is not None
    expected = round(sum(rev["values"]), 2) if mode in ("trend","compare") else rev["values"][-1]
    assert rev["value"] == expected


def test_diagnosis_mismatch_and_mixed_replies(db, latest_date):
    answer, inputs = sample(db, latest_date, "diagnosis")
    assert enrich(db, answer.replace("同星期营业额基线 ¥", "同星期营业额基线 ¥9"), inputs) == NOTICE
    assert enrich(db, answer + "\n" + answer, inputs) == {}


def test_unverified_data(db, latest_date):
    answer, inputs = sample(db, latest_date, "query")
    assert enrich(db, "8.2折需区域运营审批", inputs) == {}
    assert enrich(db, answer.replace("S0001","S0002"), inputs) == NOTICE
    assert enrich(db, answer.replace("营业额 **","营业额 **99"), inputs) == NOTICE
    assert enrich(db, answer, dict(inputs,data_end="2000-01-01")) == NOTICE
    assert enrich(db, answer.replace(str(latest_date),"2026-02-31"), inputs) == NOTICE


def test_missing_baseline(db, latest_date):
    answer, inputs = sample(db, latest_date - timedelta(days=41), "query")
    v = enrich(db, answer, inputs)["visual"]
    assert v["trend"] and v["metrics"][0]["baseline"] is None
    assert v["metrics"][0]["values"][:-1] == [None]*6
    assert v["metrics"][0]["delta"] is None
