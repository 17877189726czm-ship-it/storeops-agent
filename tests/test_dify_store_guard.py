import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
# 复现云端 02 返回结构；实际云端解析代码不在本地仓库。
guard = runpy.run_path(str(ROOT / "02_store_guard.py"),
                       init_globals={"main": lambda result: result})["main"]
diagnose = runpy.run_path(str(ROOT / "06A_mock_diagnosis.py"))["main"]


def check(**changes):
    data = dict(intent="diagnose", role="manager", scope_type="store", scope_value="S0001",
                store_id="S0001", query="诊断S0001昨天的营业额异常", metrics=["revenue"],
                date_start="2026-12-17", date_end="2026-12-17")
    data.update(changes)
    result = guard(result=dict(status="ok", message="参数校验通过", tasks=[data["intent"]],
                               params=json.dumps(data), intent=data["intent"], debug=""))
    assert type(result["params"]) is str and type(result["tasks"]) is list
    assert json.loads(result["debug"])["status"] == result["status"]
    return result


@pytest.mark.parametrize("code", ["S0001", "S0007", "S0013", "S0019"])
def test_diagnosis(code):
    result = check(query=f"诊断{code}昨天的营业额异常", scope_value=code.lower(), store_id="")
    assert result["status"] == "ok"
    assert json.loads(result["params"])["store_id"] == code
    assert diagnose(result["params"])["status_code"] == 200


@pytest.mark.parametrize("changes,status", [
    (dict(scope_value="s001", store_id="S001"), "clarify"),
    (dict(query="诊断S001"), "clarify"),
    (dict(query="诊断S00010"), "clarify"),
    (dict(store_id="S001"), "clarify"),
    (dict(query="诊断S0007"), "denied"),
    (dict(query="诊断S0001和S0007"), "denied"),
    (dict(role="ops", scope_type="region", scope_value="华东", store_id="S0007"), "clarify"),
    (dict(permission_conflict=True), "denied"),
])
def test_blocked(changes, status):
    result = check(**changes)
    assert result["status"] == status and result["params"] == "{}"


def test_area_and_passthrough():
    result = check(intent="metric_query", role="ops", scope_type="region", scope_value="华东",
                   store_id="", query="昨天华东总营业额")
    assert result["status"] == "ok" and not json.loads(result["params"])["store_id"]
    for status in ("denied", "no_data", "clarify", "unknown", "error"):
        original = dict(status=status)
        assert guard(original) is original
