import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate, schedule, parse = [runpy.run_path(str(ROOT / name))["main"] for name in (
    "02_validate_params.py", "07A_mock_schedule.py", "07B_parse_schedule.py")]


def turn(query, store="S0001", region=False, **changes):
    data = dict(intent="schedule", tasks=["schedule"], permission_conflict=False,
                need_clarification=False, store_id=store)
    data.update(changes)
    return validate(json.dumps(data), query, "ops" if region else "manager",
                    "region" if region else "store", "华东" if region else "S0001",
                    "2026-12-18", "2026-12-17")


@pytest.mark.parametrize("store", ["S0001", "S0007", "S0013", "S0019"])
def test_flow(store):
    out = turn(store+"明天怎么排班", store, True, date_start="2026-12-19", date_end="2026-12-19")
    assert out["status"] == "ok"
    response = schedule(out["params"])
    report = parse(**response)
    assert report["status"] == "ok" and "2026-12-19" in report["answer"]
    assert "高峰支援" in report["answer"] and store in report["answer"]
    print(store, report["answer"] if store == "S0001" else report["status"])


def test_holiday():
    results = [json.loads(schedule(turn(day+"排班建议", target_date=day)["params"])["body"])["data"]
               for day in ("2026-12-25", "2027-01-01")]
    assert results[1]["holiday_factor"] == 1.2
    assert results[1]["forecast_traffic"] > results[0]["forecast_traffic"]


def test_blocks():
    assert turn("昨天排了几个人")["status"] == "clarify"
    assert turn("明天排班", "", True)["status"] == "clarify"
    assert turn("S0007明天怎么排班")["status"] == "denied"
    assert turn("明天营业额", intent="metric_query", tasks=["metric_query"],
                metrics=["revenue"], date_end="2026-12-19")["status"] == "no_data"
    assert parse(**schedule(turn("S0003明天怎么排班", "S0003", True)["params"]))["status"] == "error"
    assert parse(200, "bad")["status"] == "error"
