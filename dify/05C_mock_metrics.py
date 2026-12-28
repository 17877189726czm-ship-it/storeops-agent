"""仅用于 Dify 预览。全部金额和门店均为虚构样例。"""
import json


def main(status: str, api_type: str, request_body: str, message: str, params="") -> dict:
    def reply(code, text):
        payload = ({"success": True, "data": {"answer_md": "【模拟数据】" + text}}
                   if code == 200 else {"success": False, "detail": text})
        return {"status_code": code, "body": json.dumps(payload, ensure_ascii=False)}

    if status != "ok":
        return reply(422, message or "上游参数未通过校验")
    if params:
        try:
            ctx = json.loads(params)
        except (TypeError, ValueError):
            return reply(422, "请绑定 02.params。")
        if not isinstance(ctx, dict):
            return reply(422, "问数参数格式异常。")
        if ctx.get("intent") == "metric_rank" and ctx.get("rank_by") == "change":
            east = ("华东", "华东区")
            if (ctx.get("role") != "ops" or ctx.get("permission_conflict") is not False
                    or ctx.get("scope_type") not in ("region", "group")
                    or (ctx["scope_type"] == "region" and ctx.get("scope_value") not in east)
                    or ctx.get("region") not in east):
                return reply(403, "仅支持授权的华东区排名。")
            if (ctx.get("metrics") != ["revenue"] or ctx.get("sort") != "asc"
                    or ctx.get("dimension") != "store" or ctx.get("limit") != 1
                    or any(ctx.get(k) for k in ("store_id", "city", "store_name"))
                    or ctx.get("date_start") != "2026-12-17" or ctx.get("date_end") != "2026-12-17"):
                return reply(422, "降幅排名仅支持 2026-12-17 华东区营业额降幅最大的一家门店。")
            # 与 09A 的五店基线、当日营业额一致。
            rows = {"S0001": (6250, 5000), "S0007": (5000, 4000), "S0013": (5000, 3000),
                    "S0019": (2500, 2500), "S0025": (1500, 1500)}
            store = min(rows, key=lambda s: rows[s][1] / rows[s][0])
            old, new = rows[store]
            if new >= old:
                return reply(200, "本期没有营业额下降的门店。")
            if sum(b * old == new * a for a, b in rows.values()) > 1:
                return reply(200, "多家门店营业额降幅并列，请指定要分析的门店。")
            answer = (f"【模拟数据】2026-12-17 华东区五店中 {store} 营业额降幅最大，"
                      f"较前四个同星期几均值下降 {1-new/old:.1%}（{old:,} 元 → {new:,} 元）。")
            return dict(status_code=200, body=json.dumps(dict(success=True,
                        data=dict(answer_md=answer, store_id=store)), ensure_ascii=False))
    try:
        p = json.loads(request_body)
    except (TypeError, ValueError):
        return reply(422, "请求体不是有效的 JSON")
    if not isinstance(p, dict):
        return reply(422, "请求体需要是对象")

    # 只对约定的测试请求返回样例，防止其他问题套用相同数字。
    base = {"date": "2026-12-17", "start_date": "2026-12-17",
            "region": "华东", "metrics": ["revenue"], "dimension": "none"}
    amounts = [10000, 11000, 12000, 13000, 14000, 15000, 16000]
    if api_type == "query":
        # 单一区域合计也可能被提取为 region 维度。
        if p.get("region") == "华东区":
            p["region"] = "华东"
        if p.get("store_id") == "":
            p.pop("store_id")
        p.setdefault("start_date", p.get("date"))
        if p.get("dimension", "none") in ("none", "store", "region"):
            p["dimension"] = "none"
        if p != base:
            diff = [k for k in base if p.get(k) != base[k]]
            if p.keys() - base.keys():
                diff.append("额外筛选字段")
            return reply(422, "模拟查询仅支持 2026-12-17 华东区总营业额。请检查 05A 的 "
                         + "、".join(diff) + "。")
        return reply(200, "12月17日华东区总营业额为 16,000 元。")
    if api_type == "rank" and p == dict(base, dimension="store", rank_by="value",
                                        sort="desc", limit=5):
        rows = ["%d. 样例店 %s · %s 元" % (i, name, format(amount, ","))
                for i, (name, amount) in enumerate(zip("ABCDE", [5000, 4000, 3000, 2500, 1500]), 1)]
        return reply(200, "12月17日华东区营业额前五名\n\n" + "\n".join(rows))
    if api_type == "trend" and p == dict(base, start_date="2026-12-11"):
        return reply(200, "12月11日至17日华东区营业额合计 {:,} 元，逐日上升。\n\n".format(sum(amounts))
                     + "\n".join("- 12月{}日 · {:,} 元".format(day, value)
                                 for day, value in enumerate(amounts, 11)))
    return reply(422, "当前处于模拟模式，该请求没有匹配的测试样例。")
