import csv
import io
import json
from datetime import datetime,timedelta

from app.models import QaLog
from app.services.chatflow_insights import FALLBACKS
from test_chatflow import connected, PATH

URL = PATH+"/insights"


def test_retest_breakdown(client, connected):
    login, _ = connected
    h, other = login("S0001"), login("S0001")
    sid = dict(session_id="quality-check")
    def rows(headers=h, days=7):
        return client.get(URL, headers=headers, params={"days":days}).json()["retest_rows"]
    assert rows()[0]["coverage_pct"] is None
    for reason, status in [("日期错误", "passed"), ("日期错误", None), ("服务异常", "failed")]:
        msg = client.post(PATH, headers=h, json=dict(sid,query="查询本店营业额")).json()
        base = f"{PATH}/{msg['log_id']}"
        assert client.post(base+"/assessment", headers=h, json=dict(sid,result="miss",reason=reason)).is_success
        if status:
            assert client.post(base+"/retest", headers=h, json={"status":status}).is_success
    total, failed, date_row = rows()
    assert total == dict(reason="合计", total=3, pending=1, passed=1, failed=1, reviewed=2,
                         coverage_pct=66.7, pass_pct=50)
    assert failed["reason"] == "服务异常" and failed["pass_pct"] == 0
    assert date_row["coverage_pct"] == 50 and date_row["pass_pct"] == 100
    url = URL+".csv?report=retests"
    response = client.get(url,headers=h)
    assert response.headers["cache-control"] == "no-store"
    text = response.content.decode("utf-8-sig")
    assert "查询本店营业额" not in text and "quality-check" not in text
    records = list(csv.DictReader(io.StringIO(text)))
    assert len(records)==3 and records[0]["复测覆盖率(%)"]=="66.7"
    assert records[1]["原因"]=="服务异常" and records[1]["复测通过率(%)"]=="0.0"
    assert rows(other)[0]["total"]==0 and "日期错误" not in client.get(url,headers=other).text
    assert client.get(url).status_code == 401
    assert client.get(url+"&days=8",headers=h).status_code == 422
    assert client.get(URL+".csv?report=bad",headers=h).status_code == 422
    assert client.post(base+"/retest",headers=h,json={"status":"pending"}).is_success
    assert rows()[0]["pass_pct"]==100 and rows()[0]["coverage_pct"]==33.3


def test_retest(client, connected, db, latest_date):
    login, calls = connected
    h, other = login("S0001"), login("S0001")
    sid = dict(session_id="check-again")
    msg = client.post(PATH, headers=h, json=dict(sid, query="查询本店营业额")).json()
    base = f"{PATH}/{msg['log_id']}"
    def mark(result="miss", reason=None):
        assert client.post(base+"/assessment", headers=h, json=dict(sid,result=result,reason=reason)).is_success
    def record(status, headers=h):
        return client.post(base+"/retest", headers=headers, json=dict(status=status))
    def page(status):
        return client.get(URL+"/misses",headers=h,params={"status":status}).json()["items"]
    def stats():
        return client.get(URL,headers=h).json()
    assert record("passed").status_code == 409
    mark()
    initial = stats()
    assert page("pending")[0]["dated_query"] == calls[0]["query"] == f"查询S0001在{latest_date}的营业额"
    assert record("passed",other).status_code == 404
    assert record("bad").status_code == 422
    assert record("failed").is_success and page("failed")[0]["retested_at"]
    assert record("passed").is_success and page("failed") == []
    assert stats()["retests"] == dict(pending=0, passed=1, failed=0)
    assert stats()["total"] == initial["total"]
    assert record("pending").is_success and not page("pending")[0]["retested_at"]
    assert record("passed").is_success
    mark(reason="日期错误")
    assert len(page("pending")) == 1
    mark("clear")
    assert not page("pending") and record("passed").status_code == 409
    mark()
    row = db.get(QaLog, msg["log_id"])
    row.parsed_json = json.dumps(dict(json.loads(row.parsed_json), scope_value="S0002"))
    db.commit()
    assert record("passed").status_code == 404
    assert len(calls) == 1


def test_miss_review(client, connected, db):
    login, _ = connected
    h, other = login("S0001"), login("S0001")
    url = URL+"/misses"
    sid = dict(session_id="review")
    def page(**params):
        response = client.get(url, headers=h, params=params)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        return response.json()
    for i in range(8):
        msg = client.post(PATH, headers=h, json=dict(sid,query=f"查询营业额 {i}")).json()
        log = db.get(QaLog, msg["log_id"])
        if i == 0:
            log.created_at = datetime.now()-timedelta(days=8)
        log.answer = "长"*300
        db.commit()
        endpoint = f"{PATH}/{msg['log_id']}/assessment"
        assert client.post(endpoint, headers=h, json=dict(sid,result="miss",reason="日期错误" if i%2 else None)).is_success
    first = page()
    assert "dated_query" not in first["items"][0]
    assert len(first["items"]) == 5 and first["items"][0]["query"] == "查询营业额 7"
    assert first["items"][0]["excerpt"] == "长"*240+"…"
    assert "session_id" not in first["items"][0]
    last = page(before=first["before"])
    assert [r["query"] for r in last["items"]] == ["查询营业额 2", "查询营业额 1"]
    assert last["before"] is None
    assert len(page(reason="未填写")["items"]) == 3
    assert len(page(reason="未填写", days=30)["items"]) == 4
    assert client.get(url, headers=other).json()["items"] == []
    assert client.get(url).status_code == 401
    for params in (dict(reason="无效"), dict(days=8), dict(before=0)):
        assert client.get(url, headers=h, params=params).status_code == 422
    assert client.post(endpoint, headers=h, json=dict(sid,result="clear")).is_success
    assert len(page(reason="日期错误")["items"]) == 3
    db.expire_all()
    row = db.get(QaLog, first["before"])
    row.parsed_json = json.dumps(dict(json.loads(row.parsed_json), scope_value="S0002"))
    db.commit()
    assert len(page(reason="日期错误")["items"]) == 2


def test_miss_reasons(client, connected):
    login, _ = connected
    h, other = login("S0001"), login("S0001")
    sid = dict(session_id="reasons")
    msg = client.post(PATH, headers=h, json=dict(sid, query="本店营业额")).json()
    path = f"{PATH}/{msg['log_id']}/assessment"
    def mark(reason=None, result="miss", headers=h):
        return client.post(path, headers=headers, json=dict(sid, result=result, reason=reason))
    def counts():
        stats = client.get(URL, headers=h).json()
        total = stats["total"]
        assert sum(total["reasons"].values()) == total["miss"]
        assert total["reasons"] == stats["daily"][-1]["reasons"]
        return total["reasons"]
    assert mark("日期错误", headers=other).status_code == 404
    assert mark("任意文本").status_code == 422
    assert mark("日期错误", "hit").status_code == 422
    assert mark().is_success and counts()["未填写"] == 1
    assert mark("日期错误").is_success and counts()["日期错误"] == 1
    assert mark("指标理解错误").is_success and counts()["日期错误"] == 0
    assert mark("指标理解错误").is_success and counts()["指标理解错误"] == 1
    assert "未命中（指标理解错误）" in client.post(PATH+"/report", headers=h, json=sid).text
    raw = client.get(URL+".csv", headers=h).content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(raw)))
    assert rows[0]["未命中·指标理解错误"] == rows[7]["未命中·指标理解错误"] == "1"
    assert mark().is_success and counts()["未填写"] == 1
    for result in ("hit", "clear"):
        assert mark("日期错误").is_success
        assert mark(result=result).json()["reason"] is None
        assert sum(counts().values()) == 0


def test_insights(client, connected, db):
    login,_ = connected
    a,b = login("S0001"),login("S0001")
    sid=dict(session_id="audit")
    def ask(headers):
        return client.post(PATH,headers=headers,json=dict(sid,query="查询本店营业额")).json()["log_id"]
    first, second, third = ask(a), ask(a), ask(a)
    ask(b)
    for i, log_id in enumerate([first,second,third]):
        row=db.get(QaLog,log_id)
        row.latency_ms=100*(i+1)
        if i==0:
            row.feedback="down"
        if i==1:
            row.created_at=datetime.now()-timedelta(days=6)
            row.answer=next(iter(FALLBACKS))
            row.parsed_json=json.dumps(dict(json.loads(row.parsed_json),fallback=True))
        if i==2:
            row.parsed_json=json.dumps(dict(json.loads(row.parsed_json),advice=dict(kind="排班建议",day="2026-12-24")))
    db.commit()
    def mark(log,result,h=a):
        return client.post(f"{PATH}/{log}/assessment",headers=h,json=dict(sid,result=result))
    def stats(days=7):
        return client.get(URL,headers=a,params=dict(days=days)).json()
    assert stats()["total"]["hit_pct"] is None
    assert mark(first,"hit",b).status_code==404
    assert mark(first,"miss").is_success
    assert mark(first,"hit").is_success
    assert mark(second,"hit").status_code==422
    assert mark(second,"miss").is_success
    assert mark(third,"hit").status_code==422
    assert stats(1)["total"]["replies"]==2
    assert stats(1)["total"]["hit_pct"]==100
    assert len(stats(30)["daily"])==30
    assert stats()["daily"][0]["fallbacks"]==1
    def choose(choice):
        assert client.post(f"{PATH}/{third}/decision",headers=a,json=dict(sid,decision=choice)).is_success
    choose("decline")
    choose("adopt")
    total=stats()["total"]
    assert total["replies"]==3 and total["avg_ms"]==200 and total["p95_ms"]==300
    assert total["hit_pct"]==50 and total["positive_pct"]==0 and total["adoption_pct"]==100
    assert total["decline"]==0 and stats()["kinds"][1]["adopt"]==1
    choose("undo")
    assert stats()["total"]["pending"]==1 and stats()["total"]["adoption_pct"] is None
    assert "问数核对 · 命中" in client.post(PATH+"/report",headers=a,json=sid).text
    assert mark(first,"clear").is_success and stats()["total"]["hit_pct"]==0
    response=client.get(URL+".csv",headers=a)
    rows=list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows)==12 and rows[1][:4]==["S0001","合计","3","1"]
    assert "查询本店营业额" not in response.text and "audit" not in response.text
    row=db.get(QaLog,first)
    row.parsed_json=json.dumps(dict(json.loads(row.parsed_json),scope_value="S0002"))
    db.commit()
    assert stats()["total"]["replies"]==2


def test_access(client,connected):
    login,_=connected
    h=login("S0001")
    assert client.get(URL).status_code==401
    assert client.get(URL+"?days=8",headers=h).status_code==422
    empty=client.get(URL,headers=h).json()["total"]
    assert empty["replies"]==0 and empty["p95_ms"] is None
    denied=login("S0002",grant=False)
    assert client.get(URL,headers=denied).status_code==403
    assert client.get(URL+".csv",headers=denied).status_code==403


def test_usage_from_cloud(client, connected, monkeypatch, db):
    import httpx
    from uuid import uuid4
    login, _ = connected
    a, b = login("S0001"), login("S0001")
    reports = iter([{"total_tokens":123, "currency":"USD", "total_price":"0.001", "debug":"private"},
                    {"total_tokens":0, "currency":"USD", "total_price":"0.002"},
                    {"currency":"CNY", "total_price":"0"},
                    {"total_tokens":True,"currency":"USD","total_price":"NaN"}, None])

    def post(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST",url), json=dict(
            conversation_id=str(uuid4()),answer="ok",metadata=dict(usage=next(reports))))

    monkeypatch.setattr(httpx, "post", post)
    for i in range(5):
        r = client.post(PATH, headers=a, json=dict(session_id=f"usage{i}",query="查询本店营业额"))
        assert r.status_code == 200
        assert "private" not in db.get(QaLog,r.json()["log_id"]).parsed_json
    total = client.get(URL, headers=a).json()["total"]
    assert total["tokens"] == 123 and total["token_samples"] == 2
    assert total["costs"] == {"USD":{"amount":"0.003","samples":2},"CNY":{"amount":"0","samples":1}}
    assert total["p50_ms"] <= total["p95_ms"]
    other = client.get(URL,headers=b).json()["total"]
    assert other["tokens"] is None and other["costs"] == {}


def test_slowest_replies(client, connected, db):
    login, _ = connected
    a, b = login("S0001"), login("S0001")
    for i in range(7):
        response = client.post(PATH, headers=a, json=dict(session_id="slow", query="查询本店营业额"))
        log = db.get(QaLog, response.json()["log_id"])
        log.latency_ms = 1000 * (i+1)
        if i == 6:
            log.answer = next(iter(FALLBACKS))
            log.parsed_json = json.dumps(dict(json.loads(log.parsed_json), usage={"total_tokens":0}))
    db.commit()
    report = client.get(URL, headers=a).json()
    rows = report["slowest"]
    assert [r["ms"] for r in rows] == [7000,6000,5000,4000,3000]
    assert report["total"]["p95_ms"] == rows[0]["ms"]
    assert set(rows[0]) == {"at", "ms", "fallback", "continued", "tokens"}
    assert rows[0]["fallback"] and rows[0]["continued"] and rows[0]["tokens"] == 0
    assert rows[1]["tokens"] is None
    assert client.get(URL, headers=b).json()["slowest"] == []
