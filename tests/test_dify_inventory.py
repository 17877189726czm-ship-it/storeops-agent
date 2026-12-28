import json
import runpy
from datetime import date, timedelta
from pathlib import Path

import pytest

root = Path(__file__).resolve().parents[1] / "dify"
validate, schedule, inventory, parse = [runpy.run_path(str(root / f))["main"] for f in (
    "02_validate_params.py", "07A_mock_schedule.py", "08A_mock_inventory.py", "08B_parse_inventory.py")]


def turn(q, store="S0001", area=False, **fields):
    p = dict(intent="inventory", tasks=["inventory"], metrics=[], store_id=store,
             permission_conflict=False, need_clarification=False)
    p.update(fields)
    return validate(json.dumps(p), q, "ops" if area else "manager", "region" if area else "store",
                    "华东" if area else "S0001", "2026-12-18", "2026-12-17")


@pytest.mark.parametrize("store", ["S0001", "S0007", "S0013", "S0019"])
def test_forecasts(store):
    for offset in range(1, 22):
        day = str(date(2026, 12, 17) + timedelta(days=offset))
        raw = turn(f"{store} {day}备货建议", store, True, target_date=day)["params"]
        result = inventory(raw)
        assert parse(**result)["status"] == "ok"
        data = json.loads(result["body"])["data"]
        other = schedule(json.dumps(dict(json.loads(raw), intent="schedule")))
        assert data["orders"] == json.loads(other["body"])["data"]["forecast_orders"]
        assert all(r["buy"] == 0 for r in data["rows"] if r["risk"] == "积压风险")


def test_stock():
    def rows(q):
        return json.loads(inventory(turn(q)["params"])["body"])["data"]["rows"]
    assert [r["name"] for r in rows("缺货风险")] == ["鲜牛肉", "包装餐盒"]
    assert [r["name"] for r in rows("库存积压")] == ["生菜"]
    assert rows("牛肉库存")[0]["days"] == .5
    assert rows("大米库存")[0]["risk"] == "正常"
    assert rows("大米缺货风险") == []
    assert rows("明天牛肉补多少")[0]["buy"] == 9.5
    assert rows("明天餐盒备货量")[0]["buy"] == 1380


def test_bounds():
    assert turn("S0007明天备货")["status"] == "denied"
    assert turn("当前库存", "", True)["status"] == "clarify"
    assert turn("前天库存", date_start="2026-12-16")["status"] == "no_data"
    assert turn("明天库存")["status"] == "no_data"
    assert parse(**inventory(turn("S0003库存", "S0003", True)["params"]))["status"] == "error"
    assert parse(200, "{}")["status"] == "error"
    assert parse(403, "")["status"] == "error"
    assert inventory("{}")["status_code"] == 422
