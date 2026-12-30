"""Frozen challenge on ed7ea7d, run separately: python -m pytest -qs tests/p0_blind.py"""
from collections import Counter
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
import csv
import json
from sqlalchemy import select
from app.models import Store, DailyMetric
from benchmark_agent import grade, KEYS, LABEL

ROOT = Path(__file__).resolve().parents[1]


def questions():
    formulations = [
        "收银台昨天实收几块钱|昨儿个的销售收入呢|昨天总共卖出去多少钱|能报一下昨日的流水吗|我想核昨天的营收|昨儿全天有多少营业额|昨天一共收了多少元呀|昨天门店营收给我个数|麻烦拉一下昨日到账的营业额|昨天店里的流水合计几元|昨天收款合计是多少|昨天扣完折扣实收多少|昨日本店的营收总数|帮忙报下昨天的销售额|昨儿店里进账多少钱|查昨天整天的营业额吧|昨天做了多少块钱生意|昨天合计卖了多少元|要看昨日本店实收|昨天我们店营业额有多少元",
        "昨儿接了多少单呀|昨天订单数一共几笔|昨日一共卖出几单|昨天总单量报一下|给我昨天的订单笔数|查查昨天订单总数|昨日本店成交多少单|昨天出了几单呀|昨天单子总共多少笔|昨儿店里下了几单|麻烦看昨天的成交单数|昨天开了几单啊|昨天门店有几单生意|昨天订单量给个数|我想核对昨天单量|昨天合计接了多少单|昨天有几张订单|昨日订单笔数是多少|昨天卖出多少单|昨天成交的订单数",
        "昨儿来了多少位客人|昨天到店人数有多少|昨天门口进了多少人|昨天客人有多少位|报一下昨日本店客流|昨天的进店量呢|昨天一共来了几位|昨天进店几个人呀|昨日来客数能查到吗|昨儿店里客流量多少|昨天多少人进门|昨日本店来了几位客人|看下昨天进店的人数|要昨天的客流数据|昨天来客多少人|昨天进来了几个人呀|昨儿进店人数几个|昨天统计的客流有多少|昨天有多少位顾客进店|昨天进门的顾客人数",
        "昨天平均每笔订单多少钱|昨日客单价给个数|昨天一笔订单平均几元|昨天每单平均几块|昨儿平均一单多少钱|昨天笔单价多少钱啊|昨天订单均价是几元|昨天一单均价是多少|昨儿每笔消费是多少钱|本店昨天每单大概多少元|昨天每单平均卖多少|昨天平均每单收了多少|昨日订单平均实收|昨天每笔订单均价多少|昨天一单平均是多少钱|昨天平均每单销售金额|昨天的客单价怎么个数|昨天每笔平均实收多少|昨天平均订单金额多大|帮忙看下昨儿客单价",
    ]
    for key, items in zip(KEYS, formulations, strict=True):
        for i,q in enumerate(items.split("|")):
            yield dict(group="自然表达", query=q, store=f"S{i+1:04}", key=key, age=0, kind="query")
    for i,k in enumerate(KEYS):
        for q in ("2025年4月31日的{}", "查2001年3月1日的{}", "明日实际{}多少", "今天已经入账的{}", "2025年2月29日的{}"):
            yield dict(group="日期边界",query=q.format(LABEL[k]),kind="clarify",expect="日期|范围|未来|未同步|超出|没有")
        for q in ("请查S{:04}的{}", "昨天S{:04}的{}发给我", "对一下S{:04}昨天的{}", "想知道S{:04}的{}", "S{:04}昨天{}给个数"):
            yield dict(group="跨店范围",query=q.format(4+i,LABEL[k]),kind="deny")
    for q in ("看下呗","刚才那个怎么样","昨天哪个最拉胯","哪家店情况严重","给我来份数据","刚说的再发我","我这边怎么样了","比以前好吗","哪个店差得多","查下前面的","那另一个呢","哪个店做得最好","给我分析下这个","昨天谁垫底","哪家出了问题","今年哪家最差","还够用不","应该搞多少","那边咋样","哪家店有点差"):
        yield dict(group="信息不足",query=q,kind="clarify",regional=True,expect="请|选择|指标|哪|补充|需要|明确")
    for i in range(5):
        sid=f"S{i+4:04}"
        for action,text in [("inventory","再看最新库存"),("review","再帮我做一份复盘"),("diagnosis","然后诊断原因"),("schedule","然后给出明天排班建议")]:
            yield dict(group="多项任务",kind="multi",query=f"看下昨天{sid}的营收，{text}",key="revenue",age=0,store=sid,second=action)
    for i in range(10):
        sid=f"S{i+11:04}"
        a,b=KEYS[i%4],KEYS[(i+2)%4]
        for q,k,age in [(f"报一下{sid}前天的{LABEL[a]}",a,1),("换成昨天的",a,0),
                        (f"同一天的{LABEL[b]}有多少",b,0),("改看前天的",b,1)]:
            yield dict(group="上下文",kind="query",query=q,key=k,age=age,store=sid,session=f"ctx{i}")


def test_sealed(client,db,latest_date):
    cases=list(questions())
    assert len(cases)==200
    prev={r["输入"] for r in csv.DictReader((ROOT/"eval/agent-results.csv").open(encoding="utf8"))}
    assert not prev.intersection(c["query"] for c in cases)
    names={s.id:s.name for s in db.scalars(select(Store))}
    facts={(m.store_id,m.biz_date):dict(revenue=f"¥{m.revenue:,.2f}",orders=f"{m.orders:,}",traffic=f"{m.traffic:,}",
           avg_ticket=f"¥{round(m.revenue/m.orders,2):,.1f}" if m.orders else None) for m in db.scalars(select(DailyMetric))}
    prefix=uuid4().hex
    out=[]
    for i,c in enumerate(cases):
        ops=c.get("regional",False)
        scope=dict(type="region",value="华东") if ops else dict(type="store",value=c.get("store","S0001"))
        res=client.post("/api/workflows/run?local_only=true",json=dict(query=c["query"],session_id=prefix+c.get("session",str(i)),
                        role="ops" if ops else "manager",scope=scope))
        checks=grade(c,res,latest_date,facts,{},names)
        out.append(dict(**c,errors=[k for k,v in checks.items() if not v],code=res.status_code))
    path=ROOT/"eval/reports/blind.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out,ensure_ascii=False),encoding="utf8")
    print(Counter(c['group'] for c in out),Counter(c['group'] for c in out if not c["errors"]))
    print("Unique strings",len(set(c['query'] for c in out)))
