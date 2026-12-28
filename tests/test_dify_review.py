import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate, review, parse = [runpy.run_path(str(ROOT / name))["main"] for name in (
    "02_validate_params.py", "09A_mock_review.py", "09B_parse_review.py")]


def turn(q, manager=False, **fields):
    p = dict(intent="review", tasks=["review"], permission_conflict=False, need_clarification=False)
    p.update(fields)
    return validate(json.dumps(p), q, "manager" if manager else "ops",
                    "store" if manager else "region", "S0001" if manager else "华东",
                    "2026-12-18", "2026-12-17")


def report(q, **fields):
    out = turn(q, **fields)
    assert out["status"] == "ok"
    response = review(out["params"])
    result = parse(**response)
    assert result["status"] == "ok"
    print(result["answer"])
    return json.loads(response["body"])["data"]


@pytest.mark.parametrize("sid,revenue,label", [
    ("S0001",5000,"客流下滑型"), ("S0007",4000,"客单价下滑型"),
    ("S0013",3000,"量价齐跌型"), ("S0019",2500,None)])
def test_store(sid, revenue, label):
    data = report(sid+"昨天经营日报", manager=sid=="S0001")
    assert data["current"]["revenue"] == revenue and data["count"] == 1
    assert [f["label"] for f in data["flags"]] == ([label] if label else [])


def test_area():
    data = report("华东区昨天的经营日报")
    assert data["current"]["revenue"] == 16000 and len(data["flags"]) == 3
    assert data["current"]["ticket"] == 16000/355
    week = report("华东区近7天经营周报")
    assert week["current"]["revenue"] == 91000
    assert week["start"] == "2026-12-11"
    assert report("华东区上周经营周报")["end"] == "2026-12-13"


def test_exceptions():
    assert turn("华东区日报", True)["status"] == "denied"
    assert turn("S0007日报", True)["status"] == "denied"
    assert turn("今天日报")["status"] == "no_data"
    assert turn("本周复盘")["status"] == "clarify"
    assert turn("复盘", date_start="2026-12-01", date_end="2026-12-04")["status"] == "clarify"
    assert parse(**review(turn("S0003昨天经营日报")["params"]))["status"] == "error"
    assert parse(403,"")["status"] == parse(200,"{}")["status"] == "error"
