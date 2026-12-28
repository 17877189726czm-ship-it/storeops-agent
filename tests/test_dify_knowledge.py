import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "dify"
validate = runpy.run_path(str(ROOT / "02_validate_params.py"))["main"]
parse = runpy.run_path(str(ROOT / "10B_parse_knowledge.py"))["main"]


@pytest.mark.parametrize("role,scope,value", [
    ("manager", "store", "S0001"), ("ops", "region", "华东")])
def test_rule_question(role, scope, value):
    payload = dict(intent="knowledge", tasks=["knowledge"], metrics=[],
                   permission_conflict=False, need_clarification=False)
    out = validate(json.dumps(payload), "客单价怎么算", role, scope, value,
                   "2026-12-18", "2026-12-17")
    assert (out["status"], out["intent"]) == ("ok", "knowledge")


def test_corpus():
    docs = sorted((ROOT / "knowledge").glob("*.md"))
    assert len(docs) >= 9
    for doc in docs:
        body = doc.read_text(encoding="utf-8").strip()
        result = parse([dict(metadata={"document_name": doc.name}, content=body)])
        assert result["status"] == "ok"
        assert result["evidence"] == f"[1] 《{doc.name}》\n{body}"


def test_dedup_and_cap():
    rows = [dict(title="规范", metadata=None, content=str(i)) for i in range(4)]
    out = parse([None, rows[0]] + rows)
    assert out["evidence"] == "\n\n".join(f"[{i+1}] 《规范》\n{i}" for i in range(3))


@pytest.mark.parametrize("rows,status", [
    ([], "empty"), (None, "error"), ("[]", "error"),
    ([{"content": "缺来源"}], "error"), ([{"title": "空", "content": " "}], "error")])
def test_fallback(rows, status):
    out = parse(rows)
    assert out["status"] == status and out["message"] and not out["evidence"]


def test_discount_preview():
    doc = next((ROOT / "knowledge").glob("05_*.md"))
    parts = doc.read_text(encoding="utf-8").splitlines()
    rule = next(line for line in parts if "8.5" in line)
    rows = [dict(title=doc.name, content=s) for s in
            (parts[0].lstrip("# "), "关键词　营销,折扣,审批", rule)]
    assert parse(rows[:2])["status"] == "empty"
    assert parse(rows)["evidence"] == f"[1] 《{doc.name}》\n{rule}"


def test_metadata_and_short_rule():
    title = "04_门店日常巡店标准（开店___高峰___闭店）.md"
    header = "# 门店日常巡店标准（开店 / 高峰 / 闭店）\n来源：运营中心\n类别　巡店标准"
    assert parse([dict(title=title, content=header)])["status"] == "empty"
    rule = "禁止次日补录。"
    assert parse([dict(title=title, content=rule)])["status"] == "ok"
