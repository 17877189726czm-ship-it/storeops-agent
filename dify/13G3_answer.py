import json


def main(status_code, body, request_body):
    def fail(text):
        return dict(status="error", answer=text, store_id="")

    if status_code in (401, 403):
        return fail("认证失败或复盘范围超出授权。")
    if status_code != 200:
        return fail("复盘接口暂不可用，请核对周期和数据截止日。")
    try:
        req, res = json.loads(request_body), json.loads(body)
        if res.get("code") == "incomplete_period":
            return fail("报告期或对比期数据不完整，请更换复盘日期。")
        if res["success"] is not True:
            return fail("未生成有效经营复盘。")
        report = res["data"]
        stats = report["stats"]
        store = req["store_id"]
        expected = ("store", store) if store else ("region", req["region"])
        if ((stats["scope_type"], stats["scope_value"]) != expected
                or stats["period_type"] != req["period"] or stats["start"] != req["start_date"]
                or stats["end"] != req["end_date"] or stats["store_count"] < 1
                or (store and stats["store_count"] != 1)):
            return fail("复盘范围或周期与请求不一致，请检查请求参数。")
        text = report["content_md"].strip()
        if not text or not stats["target"] or not stats["baseline"]:
            return fail("复盘正文或对比数据不完整。")
        if store:
            text = f"**门店编号 {store}**\n\n" + text
        return dict(status="ok", answer=text, store_id=store)
    except (KeyError, TypeError, ValueError, AttributeError):
        return fail("请检查 13G 返回数据和 13G1 请求变量。")
