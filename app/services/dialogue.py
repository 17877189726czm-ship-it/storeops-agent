"""工作流的澄清选择与跨轮次规则。只继承结构化查询条件。"""
import re
from datetime import date, timedelta

from .nlu import metric_followup

DECLINE = re.compile(r"跌得最多|跌的最多|跌最多|跌得最厉害|下跌最多|降得最多|降的最多|降最多")
LOW = re.compile(r"(?:哪家|哪个|哪几家).*?(?:营业额|营收|销售额)(?:比较|偏|很)?低(?!于|过|到)"
                 r"|(?:营业额|营收|销售额)(?:比较|偏|很)?低的(?:是)?哪(?:家|个)")
NEIGHBOR = re.compile(r"隔壁(?:的)?(?:门)?店|别家店|其他门店|其它门店")
PAST_SHIFT = re.compile(r"排了几|排了多少|实际出勤|实际排班|(?:昨天|昨日|上周|前天).{0,6}(?:排班记录|排班表)")
SHIFT = re.compile(r"安排人员|人员安排|安排几个人|安排人手|排班|排.{0,8}的班|排个班|排几个人|备货")
FUTURE = re.compile(r"明天|明日|后天")


def needs_context(q):
    return metric_followup(q) or re.search(
        r"^(?:那|再看|改成|换成)?(?:昨天|今天|前天|上周|本周|为什么|原因|为何)(?:的?呢)?[？?。]?$"
        r"|这家|该店|刚才|上面那家|同一家", q.strip()
    )


MISSING_CONTEXT = "暂时无法读取上次查询。请补充门店、日期和指标，例如“本店昨天营业额是多少”。"


def split_schedule(q):
    """拆分问数和未来排班，保留整句供门店及权限校验。"""
    if not SHIFT.search(q) or not re.search("营业额|营收|客流|订单|客单价|翻台率", q):
        return None
    future = FUTURE.search(q)
    past = re.search("昨天|昨日|前天|上周|近[一二三四五六七八九十0-9]+天", q)
    if not future or not past:
        return None
    return date.today() + timedelta(days=2 if future[0] == "后天" else 1)


def choice(q, pending):
    text = q.strip(" ，。？！!?")
    if pending == "schedule" and re.fullmatch(r"(?:就选|选|门店)?[sS][0-9]+", text):
        return "schedule"
    if pending == "low":
        if re.fullmatch("选?(1|一|前者|第一个|最低|看最低|绝对值|营业额最低|最低的)", text):
            return "value"
        if re.fullmatch("选?(2|二|后者|第二个|看降幅|降幅|降幅最大|下降最多|跌幅最大|看降幅最大)", text):
            return "change"
    if pending == "week":
        if re.fullmatch("是|是的|对|好|好的|确认|可以|按周环比|和上上周比|按整周对比|就按这个", text):
            return "change"
        if text in ("不", "否", "取消", "不用"):
            return "cancel"
    return None


def review_request(q):
    return bool(re.search("经营复盘|生成.{0,6}复盘|做.{0,6}复盘|复盘报告|经营日报|经营周报", q)
                and not re.search("怎么复盘|方法|规范|制度|流程|标准|模板|口径", q))


def action_followup(q):
    if re.search("整个区域|本区域|区域|集团|全部门店|所有门店|各店|全区", q):
        return False
    return review_request(q) or bool(SHIFT.search(q) and FUTURE.search(q))


def continuation(q, previous):
    return action_followup(q) or metric_followup(q) or choice(q, previous.get("pending")) or re.search(
        r"^(那|这家|该店|再|继续|只看|换成|改成|为什么|第|刚才|它的|同一家|上周呢)", q)


def unsupported_metric(q):
    if re.search("利润|毛利|赚了多少|净赚", q):
        return "利润需要扣除成本和费用，当前数据不足，无法根据营业额推算利润。"
    if re.search("房租|租金|工资总额|工资成本|薪资总额", q):
        return "当前未接入租金或员工薪资明细，无法提供这类成本数据。"
    if "人均消费" in q:
        return "人均消费需要实际消费人数。当前只能查询按订单数计算的客单价。"
    return ""


def adjacent_days(q):
    """按发生顺序对比前天与昨天，不套用同星期基线。"""
    return bool(re.search("昨天|昨日|昨儿", q) and "前天" in q
            and re.search("比|差|和|与|对照", q)
            and not re.search("大前天|今天|今日|明天|后天|趋势|排班|备货|库存|周|月|排名|哪家", q))


def standard_dialogue(q):
    return bool(review_request(q) or re.search("安排人员|人员安排|安排几个人|安排人手", q)
                or adjacent_days(q) or LOW.search(q) or DECLINE.search(q) or PAST_SHIFT.search(q)
                or NEIGHBOR.search(q) or split_schedule(q)
                or re.search(r"(哪家|哪个店).*(下降最多|降幅最大|下滑最多|跌幅最大)", q))
