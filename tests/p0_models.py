"""Opt-in Dify ablation. Run only via scripts/p0_compare.py, in a fresh test process."""
import json
import os
import re
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.cache import Cache
from app.config import settings
from app.models import DailyMetric
from app.services import qa
from app.services.llm import LLMGateway

SCENARIOS = [
    ("one","昨天本店营业额是多少","revenue",0),
    ("two","昨天本店营业额是多少","revenue",0),
    ("three","前天本店客流","traffic",1),
    ("four","前天本店客流","traffic",1),
    ("five","请结合历史基线解读昨天本店营业额","revenue",0),
    ("flow","昨日本店订单量","orders",0),
    ("flow","那前天呢","orders",1),
    ("flow","客流呢","traffic",1),
]


def score(reply, metric, day, daily):
    parsed=reply["parsed"]
    period=parsed["date_range"]
    label, expected={"revenue":("营业额",f"¥{daily.revenue:,.2f}"),
                    "traffic":("客流",f"{daily.traffic:,}"),
                    "orders":("订单量",f"{daily.orders:,}")}[metric]
    values={r.get("metric"):r.get("value") for r in (reply.get("table") or {}).get("rows",[])}
    return bool(reply["hit"] and parsed["filters"]["store_ids"]==["S0001"]
                and period["start"]==period["end"]==str(day)
                and parsed["metrics"][0]==metric and values.get(label)==expected
                and expected.replace("¥","").replace(",","") in reply["answer_md"].replace(",",""))


def compare(db,latest_date,monkeypatch,redis_url="",live=False):
    rows=[]
    days={d:db.scalar(select(DailyMetric).filter_by(store_id="S0001",biz_date=latest_date-timedelta(days=d))) for d in (0,1)}
    assert Path(db.bind.url.database).parent.name.startswith("storeops_test_")
    arms=["rule","model","hybrid","redis"] if live else ["rule"]
    for arm in arms:
        with monkeypatch.context() as mp:
            ns="storeops-p0-"+uuid4().hex
            cache=Cache(redis_url if arm=="redis" else "", namespace=ns)
            if arm=="redis" and cache.backend!="redis":
                raise RuntimeError("Redis unavailable")
            mp.setattr(qa,"cache",cache)
            if arm!="redis":
                # Disable daily-report cache only. Preserve history within each conversation.
                mp.setattr(cache,"remember",lambda key,loader,ttl:loader())
            if arm=="model":
                for attr in ("_DIRECT_STORE_QUERY","_INTERPRET_STORE","_STORE_DATE_FOLLOWUP"):
                    mp.setattr(qa,attr,re.compile(r"(?!)"))
            mp.setattr(settings,"dify_api_key","" if arm=="rule" else settings.dify_api_key)
            gateway=LLMGateway()
            for index,(session,q,k,d) in enumerate(SCENARIOS):
                start=time.perf_counter()
                reply=qa.ask(db,query=q,session_id=ns+session,role="manager",
                             scope={"type":"store","value":"S0001"},gateway=gateway)
                elapsed=round(1000*(time.perf_counter()-start))
                timings=reply["timings"]
                correct=score(reply,k,days[d].biz_date,days[d])
                used=reply["mode"]=="dify" or reply["narrative_mode"]=="dify"
                fallback=bool(timings.get("fallback"))
                rows.append(dict(arm=arm,item=index+1,ms=elapsed,correct=correct,
                    parse=reply["mode"],answer=reply["narrative_mode"],fallback=fallback,
                    model_success=used and correct and not fallback,
                    fallback_reason=timings.get("fallback"),cache=timings["summary_cache"],lookup_ms=timings["lookup_ms"]))
                print(arm,index+1,elapsed,reply["mode"],reply["narrative_mode"],flush=True)
                if live and arm=="model" and index==1 and not any(r["parse"]=="dify" for r in rows):
                    raise RuntimeError("Dify parsing unavailable for initial two requests")
            if arm=="redis" and (cache.backend!="redis" or not any(
                    r["cache"]=="hit" for r in rows if r["arm"]=="redis")):
                raise RuntimeError("No successful Redis hot read")
    return rows


def test_ablation(db,latest_date,monkeypatch):
    live=os.getenv("STOREOPS_P0_LIVE")=="yes"
    if live:
        from dotenv import dotenv_values
        config=dotenv_values(os.environ["STOREOPS_P0_FILE"],interpolate=False)
        url=(config.get("DIFY_BASE_URL") or "").rstrip("/").removesuffix("/v1")
        key=config.get("DIFY_API_KEY")
        if not url.startswith("https://") or not key:
            pytest.fail("Dify HTTPS URL or key missing",pytrace=False)
        monkeypatch.setattr(settings,"dify_base_url",url)
        monkeypatch.setattr(settings,"dify_api_key",key)
        monkeypatch.setattr(settings,"dify_app_type",config.get("DIFY_APP_TYPE") or "auto")
    assert not settings.dashscope_api_key
    rows=compare(db,latest_date,monkeypatch,os.getenv("STOREOPS_P0_REDIS",""),live)
    if live:
        assert len(rows)==32
        assert any(r["answer"]=="dify" for r in rows)
    else:
        assert all(r["correct"] and not r["model_success"] for r in rows)
    dest=Path("eval/reports")/("p0-live.json" if live else "p0-local.json")
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(rows,indent=2),encoding="utf8")
