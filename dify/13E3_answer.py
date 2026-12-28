import json


def main(status_code, body, request_body):
    def fail(message):
        return dict(status="error", answer=message, store_id="")

    if status_code in (401, 403):
        return fail("认证失败或门店超出授权范围。")
    if status_code != 200:
        return fail("暂时无法生成排班建议，请检查数据截止日、目标日期和排班服务。")
    try:
        req, res = json.loads(request_body), json.loads(body)
        d = res["data"]
        if (res["success"] is not True or d["store_id"] != req["store_id"]
                or d["biz_date"] != req["target_date"]):
            return fail("排班门店或日期与请求不一致。")
        shifts = d["shifts"]
        if not isinstance(shifts, list) or [s["name"] for s in shifts] != ["早班", "晚班", "高峰支援"]:
            return fail("班次信息不完整，请重新查询。")
        counts = [d["forecast_orders"], d["forecast_traffic"], d["max_suggested"]]
        for s in shifts:
            counts.extend([s["current"], s["suggested"]])
        if any(type(n) is not int or n < 0 for n in counts):
            return fail("预测人数或订单数据异常。")
        early, late, peak = [s["suggested"] for s in shifts]
        if max(early, late) + peak != d["max_suggested"]:
            return fail("班次与高峰人数不一致。")
        holiday = " · " + d["holiday_name"] if d.get("holiday_name") else ""
        lines = [f"**{d['store_id']} {d['store_name']} · {d['biz_date']} {d['weekday']}{holiday}**",
                 f"预计客流 {d['forecast_traffic']} 人，订单 {d['forecast_orders']} 单。高峰建议同时在岗 **{d['max_suggested']} 人**。",
                 "|班次|时段|估算配置|建议人数|调整|\n|---|---|---:|---:|---:|"]
        rows = []
        for s in shifts:
            gap = s["suggested"] - s["current"]
            note = f"增派 {gap} 人" if gap > 0 else (f"可调出 {-gap} 人" if gap < 0 else "持平")
            rows.append(f"|{s['name']}|{s['time']}|{s['current']}|{s['suggested']}|{note}|")
        lines[-1] += "\n" + "\n".join(rows)
        lines.append(f"演示库截至 {req['data_end']}。配置按门店编制估算，建议由店长核对实际出勤后确认。")
        return dict(status="ok", answer="\n\n".join(lines), store_id=d["store_id"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return fail("请检查排班接口返回及 13E1 的请求变量。")
