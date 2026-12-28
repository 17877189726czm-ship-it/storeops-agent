import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate = runpy.run_path(str(ROOT / "02_validate_params.py"))["main"]
diagnose = runpy.run_path(str(ROOT / "06A_mock_diagnosis.py"))["main"]


def check(scope="S0001", query="诊断S0001昨天的营业额异常", area=False, **fields):
    model = dict(intent="diagnose", tasks=["diagnose"], metrics=["revenue"],
                 permission_conflict=False, need_clarification=False, store_id="S0001",
                 date_start="2026-12-17", date_end="2026-12-17")
    model.update(fields)
    result = validate(json.dumps(model), query, "ops" if area else "manager",
                      "region" if area else "store", scope, "2026-12-18", "2026-12-17")
    assert set(result) == {"status", "message", "intent", "tasks", "params", "debug"}
    assert isinstance(result["tasks"], list)
    assert json.loads(result["debug"])["data"] == json.loads(result["params"])
    return result


@pytest.mark.parametrize("conflict", [True, False])
def test_format_first(conflict):
    r = check(scope="s001", permission_conflict=conflict)
    assert r["status"] == "clarify" and "scope_value" in r["message"]


@pytest.mark.parametrize("code", ["S0001", "S0007", "S0013", "S0019"])
def test_diagnosis(code):
    r = check(code.lower(), f"诊断{code.lower()}昨天的营业额异常", store_id="")
    p = json.loads(r["params"])
    assert p["scope_value"] == p["store_id"] == code
    assert diagnose(r["params"])["status_code"] == 200


@pytest.mark.parametrize("fields,expected", [
    (dict(permission_conflict=True), "denied"),
    (dict(query="诊断S0007"), "denied"),
    (dict(query="诊断S0001和S0007"), "denied"),
    (dict(store_id="S0007"), "denied"),
    (dict(query="诊断S001"), "clarify"),
    (dict(store_id="S001"), "clarify"),
    (dict(store_id="", store_name="s0001"), "ok"),
    (dict(date_end="2026-12-18"), "no_data"),
    (dict(area=True, scope="华东", store_id="S0007"), "clarify"),
    (dict(area=True, scope="华东", store_id="", query="昨天华东区总营业额",
          intent="metric_query", tasks=["metric_query"]), "ok"),
])
def test_routes(fields, expected):
    assert check(**fields)["status"] == expected
