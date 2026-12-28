"""工作流的澄清选择与跨轮次规则。只继承结构化查询条件。"""
import re
from datetime import date, timedelta

DECLINE = re.compile(r"跌得最多|跌的最多|跌最多|跌得最厉害|下跌最多|降得最多|降的最多|降最多")
LOW = re.compile(r"(?:哪家|哪个|哪几家).*?(?:营业额|营收)(?:比较|偏|很)?低(?!于|过|到)")
NEIGHBOR = re.compile(r"隔壁(?:的)?(?:门)?店|别家店|其他门店|其它门店")
PAST_SHIFT = re.compile(r"排了几|排了多少|实际出勤|实际排班|(?:昨天|昨日|上周|前天).{0,6}(?:排班记录|排班表)")
SHIFT = re.compile(r"排班|排.{0,8}的班|排个班|排几个人|备货")
FUTURE = re.compile(r"明天|明日|后天")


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


def continuation(q, previous):
    return choice(q, previous.get("pending")) or re.search(
        r"^(那|这家|该店|再|继续|只看|换成|改成|为什么|第|刚才|它的|同一家|上周呢)", q)


def standard_dialogue(q):
    return bool(LOW.search(q) or DECLINE.search(q) or PAST_SHIFT.search(q)
                or NEIGHBOR.search(q) or split_schedule(q)
                or re.search(r"(哪家|哪个店).*(下降最多|降幅最大|下滑最多|跌幅最大)", q))
