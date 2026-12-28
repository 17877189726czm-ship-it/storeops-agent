"""追加到 Dify 02 原代码末尾。保留原 main 和全部变量绑定。"""
import json
import re


def _guard_store(result):
    # 不覆盖上游已作出的拒绝、澄清、无数据等判断。
    if result.get("status") != "ok":
        return result

    def block(status, message):
        debug = {"status": status, "message": message, "stage": "store_guard"}
        return {**result, "status": status, "message": message, "params": "{}",
                "debug": json.dumps(debug, ensure_ascii=False)}

    try:
        p = json.loads(result["params"])
    except (KeyError, TypeError, ValueError):
        p = None
    if not isinstance(p, dict) or not isinstance(p.get("query"), str) or not p["query"].strip():
        return block("error", "缺少有效的原始问题或参数，请检查 02 节点。")

    role, scope = p.get("role"), p.get("scope_type")
    value = str(p.get("scope_value") or "").strip()
    if (role not in ("manager", "ops") or scope not in ("store", "region", "group")
            or (role == "manager" and scope != "store") or p.get("permission_conflict")):
        return block("denied", "角色与数据范围不匹配。")
    if scope == "region" and not value:
        return block("denied", "缺少授权区域。")

    def valid(code):
        return bool(re.fullmatch(r"S[0-9]{4}", code))

    if scope == "store":
        value = value.upper()
        if not valid(value):
            return block("clarify", "门店授权编号格式错误，请核对输入参数 scope_value，应为 S 加四位数字，例如 S0001。")
        p["scope_value"] = value

    # 中文可以紧邻编号。保留错误长度和后缀，以便拒绝截断或补零。
    ids = set(re.findall(r"(?<![A-Z0-9])S[0-9][A-Z0-9]*", p["query"].upper()))
    if any(not valid(code) for code in ids):
        return block("clarify", "问题中的门店编号应为 S 加四位数字，请核对原始编号。")
    if scope == "store" and ids - {value}:
        return block("denied", "只能查询授权门店，问题中包含其他门店编号。")
    if len(ids) > 1:
        return block("clarify", "当前门店编号字段仅支持一家门店，请分开查询。")

    store = str(p.get("store_id") or "").strip().upper()
    name = str(p.get("store_name") or "").strip()
    if valid(name.upper()):
        if store and store != name.upper():
            return block("clarify", "门店名称字段和编号字段不一致，请确认门店编号。")
        store, p["store_name"] = name.upper(), ""
    if store and not valid(store):
        return block("clarify", "解析出的门店编号格式异常，请核对编号后重试。")
    if scope == "store" and store and store != value:
        return block("denied", "解析出的门店超出授权范围。")
    if ids and store and store not in ids:
        return block("clarify", "问题中的编号与解析结果不一致，请确认要查询的门店。")
    if ids:
        store = next(iter(ids))
    if p.get("intent") == "diagnose" and not store and not p.get("store_name"):
        if scope != "store":
            return block("clarify", "请指定要诊断的门店编号，例如 S0001。")
        store = value
    p["store_id"] = store
    debug = {"status": "ok", "message": result["message"], "data": p}
    return {**result, "params": json.dumps(p, ensure_ascii=False),
            "debug": json.dumps(debug, ensure_ascii=False)}


_original_parse_02 = main


def main(*args, **kwargs):
    return _guard_store(_original_parse_02(*args, **kwargs))
