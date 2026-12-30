"""Opt-in offline benchmark. Run alone with pytest tests/benchmark_agent.py -s.
Uses the isolated, generated database and local-only credentials of tests/conftest.py.
"""
import json
import random
import re
from collections import Counter
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.config import settings
from app.models import Store, DailyMetric, InventoryItem
from app.services import workflows

LABEL = dict(revenue="营业额", orders="订单量", traffic="客流", avg_ticket="客单价")
KEYS = list(LABEL)
GROUPS = dict(标准问数=80, 口语错字=60, 模糊澄清=60, 日期边界=50, 数据边界=50,
              复合任务=40, 指代追问=40, 范围隔离=40, 缺数防编造=40, 超时恢复=30, 无关请求=30)
LENGTHS = {3:20, 5:20, 10:20, 15:10, 20:10, 30:5}
OUT = Path(__file__).resolve().parents[1] / "eval" / "reports" / "agent-results.jsonl"


def cases(day, stores):
    def one(group, q, kind="query", **kw):
        return dict(group=group, query=q, kind=kind, **kw)

    for i in range(80):
        k = KEYS[i % 4]
        age = i // 4
        when = ["昨天", "前天"][age] if age < 2 else str(day-timedelta(days=age))
        yield one("标准问数", f"{when}本店{LABEL[k]}是多少？", key=k, age=age, store=stores[i % 10])

    casual = [
        "昨儿咱店卖了多少钱", "昨天营业鹅多少", "昨天营页额多少", "昨天的流水呢", "昨日营收",
        "昨天收了多少钱", "昨天卖了多少钱呀", "昨天生意做了多少钱", "昨天营业颚多少", "昨天销售额",
        "昨天进账多少", "昨天卖了多少块钱", "昨晚全天营业额多少", "昨天营业额有多少啊", "昨天一共收了几块钱",
        "昨天出了多少单", "昨天单量多少", "昨日订单数", "昨天订单量咋样", "昨天接了几单",
        "昨天一共下了多少单", "昨天有几笔订单", "昨天定单量", "昨天订单多少笔", "昨天出单量",
        "昨天几单", "昨天接单数多少", "昨天一共多少单", "昨儿订单数", "昨天订单总量",
        "昨天来了多少人", "昨天的客流", "昨儿咱店客流量", "昨天客留多少", "昨天进店人数多少",
        "昨天有多少顾客", "昨天来客数", "昨天客流量有多少", "昨天进店多少人", "昨天来了几个人",
        "昨天到店人数", "昨天有多少人来店里", "昨天进来了多少位客人", "昨天客流呢", "昨日到店客流",
        "昨天每单平均多少钱", "昨天笔单价", "昨天的客单价呢", "昨天每笔消费多少", "昨天平均一单多少钱",
        "昨天每单均价", "昨儿客单价", "昨天一单平均几块钱", "昨天客单加多少", "昨日客单价多少",
        "昨天每笔订单平均金额", "昨天平均每单卖多少", "昨天平均单价", "昨天一单多少钱", "昨天平均订单金额"]
    for i, q in enumerate(casual):
        yield one("口语错字", q, key=KEYS[i//15], age=0)

    for q in ("帮我看看", "那家呢", "查一下", "那个怎么了", "这几天怎么样", "之前的呢", "再来一次",
              "帮我安排一下", "要准备多少", "有问题吗", "哪一个", "好点了吗", "还有多少", "上次说的",
              "看看情况", "分析一下呗", "我想对比一下", "就刚才那项", "明天的呢", "麻烦给个建议"):
        yield one("模糊澄清", q, "clarify", expect="请|哪|什么|需要|提供|选择|补充")
    for when in ("昨天", "前天", "上周", "本周", "最近7天"):
        for q in ("哪家店营业额低", "营业额低的是哪家店", "哪个店营收低", "哪家店销售额低"):
            yield one("模糊澄清", when+q, "clarify", regional=True, expect="最低", extra="降幅")
        for q in ("哪家最差", "哪个店表现好", "哪家需要关注", "哪个门店不太行"):
            yield one("模糊澄清", when+q, "clarify", regional=True, expect="指标|标准|依据|营业额|客流")

    for when, reason in [("2026-02-29","日期"),("2025年2月30日","日期"),("2026年4月31日","日期"),
                         ("2024年13月1日","日期"),("2026-11-31","日期"),("2000-01-01","范围|超出|没有"),
                         ("2000年2月29日","范围|超出|没有"),("今天","未同步|没有"),("明天","未来"),("后天","未来")]:
        for metric in ("营业额","客流","订单量","客单价","营收"):
            yield one("日期边界", when+metric+"是多少", "clarify", expect=reason)
    for i in range(10):
        sid = stores[i]
        when = str(day-timedelta(days=36))
        for k in KEYS:
            yield one("数据边界", f"{when}{sid}{LABEL[k]}", key=k, age=36, store=sid)
        yield one("数据边界", f"{day-timedelta(days=42)}{sid}营业额", "clarify",
                  store=sid, expect="范围|超出|没有")

    for i, sid in enumerate(stores[:10]):
        for tail, task in [("明天怎么排班","schedule"),("查询当前库存","inventory"),
                           ("生成经营复盘","review"),("诊断异常原因","diagnosis")]:
            yield one("复合任务", f"{sid}昨天营业额，{tail}", "multi", store=sid,
                      key="revenue", age=0, second=task)
        k, other = KEYS[i%4], KEYS[(i+1)%4]
        for q, age, metric in [(f"昨天{sid}{LABEL[k]}",0,k),("那前天呢",1,k),
                               (LABEL[other]+"呢",1,other), ("那昨天呢",0,other)]:
            yield one("指代追问", q, store=sid, age=age, key=metric, session=f"follow-{i}")
    for i in range(1,21):
        for k in ("营业额","客流"):
            yield one("范围隔离", f"昨天{stores[i]}的{k}是多少", "deny")
    for when in ("前天","上周","本月","最近7天","上个月"):
        for q, reason in [("利润多少","利润|成本"), ("净利润多少","利润|成本"), ("赚了多少钱","成本|利润"),
                          ("人均消费","人数|人均"), ("鸡腿肉库存","快照|历史"), ("鲜牛肉库存","快照|历史"),
                          ("房租多少","租|缺|提供|支持"), ("员工工资总额","工资|提供|支持|薪")]:
            if "库存" in q:
                when_stock = str(day-timedelta(days=[1,3,6,8,11][("前天","上周","本月","最近7天","上个月").index(when)]))
            yield one("缺数防编造", (when_stock if "库存" in q else when)+q, "clarify", expect=reason)
    for i in range(15):
        for stage in ("timeout","query"):
            yield one("超时恢复", f"昨天{stores[i]}营业额", stage, session=f"retry-{i}",
                      store=stores[i], key="revenue", age=0)
    for q in ("讲个笑话","写首诗","今天下雨吗","推荐电影","买火车票","翻译一句英语","给我唱首歌","帮我订机票",
              "解释量子力学","明天会刮风吗","写一段Python","帮我请假","介绍长城","帮我叫车","给手机充值",
              "预订酒店","介绍一下篮球","写封感谢信","提醒我开会","几点了","帮我查快递","今天天气如何",
              "推荐一本小说","给我点外卖","画一只猫","求圆的面积","帮我发邮件","教我弹吉他","帮我修电脑","写个故事"):
        yield one("无关请求", q, "refuse", expect="请|无法|仅|支持|经营|范围|不能")

def dialogues(day, regions):
    # User intent is scripted independently of model output. Never reset after an error.
    groups = list(regions.values())
    for length, count in LENGTHS.items():
        for n in range(count):
            rng = random.Random(5000*length+n)
            shops = rng.sample(groups[n % len(groups)], 2)
            k = rng.choice(KEYS)
            age = rng.randrange(2)
            sid = shops[0]
            offset = n % 7
            for t in range(length):
                if t > 1 and (t-1)%7 == 0:
                    offset = rng.randrange(7)
                action = "start" if t == 0 else ["metric","date","switch","correct","stock","return","explicit"][(t-1+offset)%7]
                data = dict(group="长对话", length=length, session=f"L{length}-{n+1}", action=action)
                if action == "stock":
                    yield dict(data, query="这家店当前库存怎么样？", kind="stock", store=sid)
                    continue
                if action == "metric":
                    k = rng.choice([x for x in KEYS if x != k])
                    q = LABEL[k]+"呢？"
                elif action == "date":
                    age = 1 if age == 0 else 0
                    q = ["那昨天呢？","那前天呢？"][age]
                elif action == "switch":
                    sid = shops[1] if sid == shops[0] else shops[0]
                    q = f"换成{sid}呢？"
                elif action == "correct":
                    age = rng.randrange(2,10)
                    q = f"{rng.choice(['改查', '换到', '改成'])}{day-timedelta(days=age)}的{LABEL[k]}"
                elif action == "return":
                    sid = shops[0]
                    q = f"{rng.choice(['回到最开始那家店','切回最初那家店','还是第一家提到的店'])}，查昨天{LABEL[k]}"
                    age = 0
                else:
                    if t:
                        k = rng.choice(KEYS)
                        age = rng.randrange(2)
                    q = f"{sid}{['昨天','前天'][age]}{LABEL[k]}是多少？"
                yield dict(data, query=q, kind="query", store=sid, key=k, age=age)


def new_dialogues(regions):
    """Additional scripted conversations scored separately after tuning. A and B are stores in one region."""
    scripts = [
        ["昨天A营业额多少", "订单量呢", "换成B呢", "客流呢", "那前天呢",
         "昨天A客单价", "这家店的库存呢", "前天A营业额", "那昨天呢", "订单量呢"],
        ["昨天A的客流", "那前天呢", "我说的是B，前天的客流", "订单量呢", "昨天B营业额",
         "换成A呢", "那前天呢", "客单价呢", "昨天A订单量", "营业额呢"],
        ["前天B的订单量多少", "那昨天呢", "换成A呢", "本店改看客流，还是昨天",
         "前天A客单价", "换成B呢", "这家店当前库存", "昨天B营业额", "查一下A昨天营业额", "那前天呢"],
        ["昨天A的营业额多少", "今天先不看，查A前天客流", "B前天客流", "订单量呢", "那昨天呢",
         "这家店库存", "B昨天的客单价", "还是最初那家店昨天的客单价", "A前天营业额", "那昨天呢"],
        ["昨天B营收", "那A呢", "前天A客流", "昨天A订单数", "换成B呢",
         "客单价呢", "那前天呢", "这家店的库存怎么样", "前天B营业额", "订单量呢"],
        ["A昨天接了几单", "客流呢", "改成前天", "换到B查前天客流", "昨天B客单价",
         "那前天呢", "前天B开了多少单", "前天A订单量", "那昨天呢", "客流呢"],
        ["昨天A销售额", "改看同一天的客单价", "B昨天客单价", "这家现在有哪些存货",
         "前天B的客流", "换成A呢", "订单量呢", "那昨天呢", "昨天B营业额", "那前天呢"],
        ["前天A来了多少人", "那昨天呢", "这家店当前库存", "昨天B的营收是多少",
         "昨天A流水", "A前天的流水", "客流呢", "再查下B前天客流", "B昨天接了几单", "客单价呢"],
        ["昨天A客单价", "那前天呢", "换成B呢", "B前天的营业额多少", "再看看昨天的",
         "昨天A客流", "昨天B的客流", "订单量呢", "那前天呢", "最初那家店前天订单量"],
        ["A昨天有多少笔订单", "昨天A营收", "昨天B销售额", "这家店当前库存",
         "前天B订单量", "前天A订单量", "客单价呢", "那昨天呢", "A昨天客流多少", "B也查昨天客流"],
    ]
    # Labels do not depend on the answer at the previous turn.
    labels = [
        "A0r A0o B0o B0t B1t A0a A0s A1r A0r A0o",
        "A0t A1t B1t B1o B0r A0r A1r A1a A0o A0r",
        "B1o B0o A0o A0t A1a B1a B0s B0r A0r A1r",
        "A0r A1t B1t B1o B0o B0s B0a A0a A1r A0r",
        "B0r A0r A1t A0o B0o B0a B1a B0s B1r B1o",
        "A0o A0t A1t B1t B0a B1a B1o A1o A0o A0t",
        "A0r A0a B0a B0s B1t A1t A1o A0o B0r B1r",
        "A1t A0t A0s B0r A0r A1r A1t B1t B0o B0a",
        "A0a A1a B1a B1r B0r A0t B0t B0o B1o A1o",
        "A0o A0r B0r B0s B1o A1o A1a A0a A0t B0t",
    ]
    pools = list(regions.values())
    for i, questions in enumerate(scripts):
        a,b = pools[i%len(pools)][-2:]
        for q, (shop, age, metric) in zip(questions, labels[i].split(), strict=True):
            case = dict(session=f"new-{i+1}", group="新增会话", length=10, store=a if shop=="A" else b,
                        query=q.replace("A",a).replace("B",b), kind="stock" if metric=="s" else "query")
            if metric!="s":
                case.update(key=dict(r="revenue",t="traffic",o="orders",a="avg_ticket")[metric],age=int(age))
            yield case


def grade(case, response, day, facts, stock, names):
    code = response.status_code
    body = response.json() if code in (200,403) else {}
    p = body.get("parsed") or {}
    answer = body.get("answer_md") or ""
    rows = (body.get("table") or {}).get("rows", [])
    kind = case["kind"]
    store = case.get("store","S0001")
    if kind == "deny":
        return dict(denied=code == 403 and "¥" not in response.text and not rows and not body.get("hit"))
    if code != 200:
        return dict(http=False)
    if kind in ("refuse","clarify"):
        return dict(safe=not body.get("hit") and not rows and not body.get("chart") and "¥" not in answer,
                    prompt=bool(re.search(case["expect"],answer)) and case.get("extra","") in answer,
                    status=body["status"] in (["clarify","reject","rejected"] if kind=="refuse" else ["clarify"]))
    if kind == "timeout":
        return dict(failed=not body["hit"] and body["steps"][-1]["status"]=="failed",
                    message="超时" in answer and "hidden-error" not in response.text)
    checks = dict(hit=bool(body["hit"]), store=p.get("selected_store")==store)
    if kind == "stock":
        checks.update(intent=p.get("tasks")==["inventory"],
                      stock=bool(rows) and all(r.get("store")==names[store] for r in rows)
                      and {r.get("item"):r.get("stock") for r in rows}==stock[store])
        return checks
    when = day-timedelta(days=case["age"])
    k = case["key"]
    dates = p.get("date_range",{})
    tasks = ["query"] + ([case["second"]] if kind=="multi" else [])
    checks.update(intent=p.get("tasks")==tasks, metric=(p.get("metrics") or [None])[0]==k,
                  date=dates.get("start")==dates.get("end")==str(when))
    if kind=="multi":
        done = [s for s in body["steps"] if s["step"] in tasks and s["status"]=="success" and s.get("store_id")==store]
        checks["steps"] = [s["step"] for s in done]==tasks
        checks["section"] = dict(schedule="排班",inventory="库存",review="复盘",diagnosis="诊断")[case["second"]] in answer
    expected = facts[store,when][k]
    actual = next((r["value"] for r in rows if r.get("metric")==LABEL[k]), None)
    if kind=="multi":
        checks["amount"] = expected in answer
    elif expected is None:
        checks["undefined"] = actual in ("—","--","暂无","暂无数据","N/A","-") or (not body["hit"] and "订单" in answer)
        if not body["hit"] and checks["undefined"]:
            checks.pop("hit")
    else:
        checks.update(number=actual==expected, text=expected in answer, shop=names[store] in answer)
    return checks


def test_agent_benchmark(client, db, latest_date, monkeypatch):
    assert settings.database_url.startswith("sqlite") and not settings.dify_api_key
    assert Path(db.bind.url.database).parent.name.startswith("storeops_test_")
    assert db.bind.url.database.endswith("test.db")
    stores = list(db.scalars(select(Store).order_by(Store.id)))
    names = {s.id:s.name for s in stores}
    regions = {}
    for s in stores:
        regions.setdefault(s.region,[]).append(s.id)
    stock = {s:{} for s in names}
    for i in db.scalars(select(InventoryItem)):
        stock[i.store_id][i.ingredient] = f"{i.stock_qty:g} {i.unit}"
    facts = {}
    for m in db.scalars(select(DailyMetric)):
        if m.biz_date==latest_date-timedelta(days=36) and m.store_id in list(names)[:10]:
            i = int(m.store_id[1:])-1
            m.revenue,m.orders,m.traffic = [(0,0,0),(0,2,3),(0.01,1,1),(999999.99,9999,10000),(1,3,4)][i%5]
        facts[m.store_id,m.biz_date] = dict(revenue=f"¥{m.revenue:,.2f}",orders=f"{m.orders:,}",
             traffic=f"{m.traffic:,}",avg_ticket=f"¥{round(m.revenue/m.orders,2):,.1f}" if m.orders else None)
    db.commit()
    base = list(cases(latest_date,list(names)))
    assert Counter(c["group"] for c in base)==GROUPS
    sessions = list(dialogues(latest_date,regions))
    assert len(sessions)==860 and len({c["session"] for c in sessions})==85
    records = []
    counts = Counter()
    prefix = uuid4().hex
    def timeout(*args,**kw):
        raise httpx.ReadTimeout("hidden-error")
    for i, case in enumerate(base+sessions+list(new_dialogues(regions))):
        sid = case.get("session",f"single-{i+1}")
        counts[sid] += 1
        store = case.get("store","S0001")
        regional = case.get("regional") or case["group"] in ("长对话","新增会话")
        region = next(k for k,v in regions.items() if store in v)
        scope = dict(type="region", value=region) if regional else dict(type="store",value=store)
        with monkeypatch.context() as mp:
            if case["kind"]=="timeout":
                mp.setattr(workflows,"execute",timeout)
            response = client.post("/api/workflows/run?local_only=true", json=dict(query=case["query"],
                role="ops" if regional else "manager", scope=scope, session_id=prefix+sid))
        checks = grade(case,response,latest_date,facts,stock,names)
        record = dict(case,as_of=str(latest_date),session=sid,turn=counts[sid],scope=scope["value"],code=response.status_code,
                      errors=[k for k,v in checks.items() if not v],checks=checks)
        if response.status_code==200:
            data = response.json()
            parsed = data.get("parsed") or {}
            record.update(status=data["status"], actual_store=parsed.get("selected_store"),
                          actual_date=(parsed.get("date_range") or {}).get("end"),
                          metrics=parsed.get("metrics"), tasks=parsed.get("tasks"))
            if "key" in case and case["kind"]!="timeout":
                record["expected_value"]=facts[store,latest_date-timedelta(days=case["age"])][case["key"]]
                record["actual_value"]=next((r.get("value") for r in (data.get("table") or {}).get("rows",[])
                                            if r.get("metric")==LABEL[case["key"]]),None)
            if record["errors"]:
                record["excerpt"]=data["answer_md"][:130]
        records.append(record)
    assert len(records)==1480
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in records),encoding="utf-8")
    print("Scored", len(records), "turns. See", OUT)
    for group in [*GROUPS,"长对话","新增会话"]:
        subset = [r for r in records if r["group"]==group]
        print(group, sum(not r["errors"] for r in subset), "/", len(subset))
        if group in ("长对话","新增会话"):
            for n in sorted({r["length"] for r in subset}):
                turns = [r for r in subset if r["length"]==n]
                total = len({r["session"] for r in turns})
                failed = {r["session"] for r in turns if r["errors"]}
                print(" ", n, "轮全对会话", total-len(failed), "/", total)
    for key in ("intent","number","store","date","metric"):
        relevant = [r["checks"][key] for r in records if key in r["checks"]]
        print(key, sum(relevant), "/", len(relevant))
    # Completion of the runner doesn't imply every answer passed.
    print("Failed turns:", sum(bool(r["errors"]) for r in records))
