"""根据已验证的门店、日期和固定节点输出生成下一步操作。"""
import re
from datetime import date, timedelta


def next_steps(answer, inputs, extra):
    store = inputs["scope_value"]
    today = date.fromisoformat(inputs["current_date"])
    cutoff = date.fromisoformat(inputs["data_end"])
    tomorrow = today + timedelta(days=1)
    text = answer.replace("\r\n", "\n")
    if set(re.findall(r"S[0-9]{4}", text.upper())) - {store}:
        return None
    visual = extra.get("visual")
    day = tomorrow
    advice = None
    suggestions = []

    def add(label, query):
        suggestions.append(dict(type="ask", label=label, query=query))

    def valid(d):
        return d >= today and 1 <= (d-cutoff).days <= 21

    if visual:
        end = visual["dates"][-1]
        if " 经营诊断**" in text:
            advice = dict(kind="经营诊断", day=end)
        else:
            add(f"诊断 {end} 营业额", f"诊断{store}在{end}的营业额异常")
        if valid(day):
            add(f"生成 {day} 排班", f"请给{store}生成{day}的排班建议")
        add(f"查看 {end} 客流", f"查询{store}在{end}的客流")
        add(f"复盘 {end}", f"请生成{store}在{end}的单日经营复盘报告")
    else:
        schedule = re.search(r"^\*\*" + re.escape(store) + r" [^\n*]+ · (\d{4}-\d{2}-\d{2}) [^\n]*\*\*$", text, re.M)
        stock = re.search(r"^\*\*" + re.escape(store) + r" [^\n*]+ · 库存快照 " + str(cutoff) + r"\*\*$", text, re.M)
        plan = re.search(r"^\*\*(\d{4}-\d{2}-\d{2}) 备货建议\*\* · 预测订单 ", text, re.M)
        try:
            if (schedule and not stock and f"演示库截至 {cutoff}。" in text
                    and all("|"+s+"|" in text for s in ("早班", "晚班", "高峰支援"))):
                day = date.fromisoformat(schedule[1])
                if not valid(day):
                    return None
                advice = dict(kind="排班建议", day=str(day))
            elif stock and not schedule and "来源：SQLite 演示库 · 仅供参考，未下单。" in text:
                if plan and "|建议补货|" in text:
                    day = date.fromisoformat(plan[1])
                    if not valid(day):
                        return None
                    advice = dict(kind="备货建议", day=str(day))
                elif "|可用天数|" not in text:
                    return None
            else:
                return None
        except ValueError:
            return None
        if valid(day):
            if plan:
                add(f"查看 {day} 排班", f"请给{store}生成{day}的排班建议")
            else:
                add(f"生成 {day} 备货建议", f"请给{store}生成{day}的备货建议")
        if advice:
            add(f"核对 {cutoff} 库存", f"查询{store}在{cutoff}的库存快照")
    extra["suggestions"] = suggestions
    return advice
