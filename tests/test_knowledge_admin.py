"""Knowledge lifecycle through the HTTP API, using a separate temporary catalog."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base, get_db
from app.models import KnowledgeDoc, KnowledgeTrash, KnowledgeVersion

DOC = dict(title="蓝莓节折扣审批", content="蓝莓节专享折扣须由风铃主管签字。",
           source="运营部", tags="蓝莓节，审批,审批", doc_type="营销规范")
ROOT = "/api/knowledge"


@pytest.fixture
def kb(client, tmp_path):
    from app.main import app
    engine = create_engine("sqlite:///" + (tmp_path/"catalog.db").as_posix())
    Base.metadata.create_all(engine, tables=[KnowledgeDoc.__table__, KnowledgeTrash.__table__, KnowledgeVersion.__table__])
    sessions = sessionmaker(engine, expire_on_commit=False)

    def database():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    try:
        yield client
    finally:
        del app.dependency_overrides[get_db]
        engine.dispose()


def test_knowledge_lifecycle(kb: TestClient):
    docs = ROOT + "/docs"
    url = docs + "/" + str(kb.post(docs, json=DOC).raise_for_status().json()["id"])
    first = kb.get(url).json()
    assert first["tags"] == "蓝莓节,审批"
    assert kb.get(docs, params={"q":"运营部"}).json()["total"] == 1

    def hits():
        return kb.get(ROOT + "/search", params={"q":"蓝莓节折扣审批"}).json()["items"]

    assert "风铃主管" in hits()[0]["snippet"]
    expected = {"expected": first["updated_at"]}
    new = dict(DOC, content="蓝莓节专享折扣改由春雨主管审批。")
    kb.put(url, params=expected, json=new).raise_for_status()
    assert "春雨主管" in hits()[0]["snippet"]
    assert kb.put(url, params=expected, json=DOC).status_code == 409
    assert kb.delete(url, params=expected).status_code == 409
    kb.delete(url).raise_for_status()
    assert not hits()
    assert kb.get(url).status_code == 404
    assert kb.get(docs).json()["total"] == 0
    deleted = kb.get(ROOT+"/trash").json()["items"]
    assert deleted[0]["id"] == first["id"]
    restore = ROOT + "/trash/" + str(first["id"]) + "/restore"
    kb.post(restore).raise_for_status()
    assert kb.get(url).json()["content"] == new["content"]
    assert hits()[0]["id"] == first["id"]
    assert kb.get(ROOT+"/trash").json()["items"] == []


def test_batch_atomic_duplicate_and_invalid(kb):
    docs = ROOT + "/docs"
    batch = ROOT + "/import"
    kb.post(docs, json=DOC).raise_for_status()
    second = dict(DOC, title="晨会备忘")
    for items, status in [([second, DOC],409), ([second, second],409),
                          ([second, dict(DOC,content=" ")],422), ([second]*11,422),
                          ([dict(DOC, content="文"*15001)],422)]:
        assert kb.post(batch, json={"items":items}).status_code == status
        assert kb.get(docs).json()["total"] == 1
    kb.post(batch,json={"items":[second,dict(DOC,title="交接制度")]}).raise_for_status()
    data = kb.get(docs,params={"compact":True}).json()
    assert data["total"] == 3 and all("content" not in row for row in data["items"])


def test_knowledge_permissions(client, db, monkeypatch, any_store):
    import secrets
    from app.auth import provision
    monkeypatch.setattr(settings, "auth_enabled", True)
    for role, value in [("ops",any_store["region"]),("manager",any_store["id"]),("admin","")]:
        name = "kb_" + role
        password = secrets.token_urlsafe(18)
        provision(db,name,password,role,value)
        token = client.post("/api/auth/login",json=dict(username=name,password=password)).json()["access_token"]
        headers = {"Authorization":"Bearer "+token}
        assert client.get(ROOT+"/docs",headers=headers).status_code == 200
        if role == "admin":
            assert client.get(ROOT+"/trash",headers=headers).status_code == 200
            continue
        assert client.post(ROOT+"/docs", headers=headers, json=DOC).status_code == 403
        assert client.post(ROOT+"/import", headers=headers,json={"items":[DOC]}).status_code == 403
        assert client.get(ROOT+"/trash",headers=headers).json()["items"] == []
        scoped = dict(DOC,scope_type="store" if role=="manager" else "region",scope_value=value)
        created = client.post(ROOT+"/docs",headers=headers,json=scoped).raise_for_status().json()
        path = ROOT+"/docs/"+str(created["id"])
        assert client.get(path,headers=headers).json()["editable"]
        assert client.put(path,headers=headers,json=DOC).status_code == 422
        client.delete(path,headers=headers).raise_for_status()
        assert len(client.get(ROOT+"/trash",headers=headers).json()["items"]) == 1
        if role=="ops":
            ops_id=created["id"]
        else:
            assert client.post(f"{ROOT}/trash/{ops_id}/restore", headers=headers).status_code==404


def preview(kb, name, data):
    return kb.post(ROOT+"/preview", params={"filename": name}, content=data,
                   headers={"Content-Type": "application/octet-stream"})


def test_previews_are_drafts_and_publish_updates_search(kb):
    from io import BytesIO
    from zipfile import ZipFile
    from openpyxl import Workbook

    buf = BytesIO()
    with ZipFile(buf, "w") as docx:
        docx.writestr("word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>芒果节营销规范</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>折扣审批由果园主管签字</w:t></w:r></w:p>'
            '</w:tc></w:tr></w:tbl></w:body></w:document>')
    word = preview(kb, "制度.docx", buf.getvalue()).raise_for_status().json()["items"][0]
    assert word["doc_type"] == "营销规范" and "果园主管" in word["content"]
    assert word["segments"] == 2 and "折扣" in word["tags"]
    book = Workbook()
    sheet = book.active
    sheet.title = "经营口径"
    sheet.append(["指标","目标值","计算公式"])
    sheet.append(["夏季损耗率",.0375,"=1/2"])
    sheet["B2"].number_format = "0.00%"
    book.create_sheet("隐藏").sheet_state = "hidden"
    stream = BytesIO()
    book.save(stream)
    excel = preview(kb, "指标口径.xlsx", stream.getvalue()).raise_for_status().json()
    assert excel["warnings"]
    row = excel["items"][0]
    assert "3.75%" in row["content"] and "经营口径·第2行" in row["content"]
    assert row["doc_type"] == "指标口径" and "=1/2" in row["content"]
    assert kb.get(ROOT+"/docs").json()["total"] == 0
    for draft in (row, word):
        draft.pop("segments")
    kb.post(ROOT+"/import", json={"items":[word,row]}).raise_for_status()
    assert "3.75%" in kb.get(ROOT+"/search",params={"q":"夏季损耗率"}).json()["items"][0]["snippet"]


def test_pdf_location_preview_and_unreadable_files(kb):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = PdfWriter()
    writer.add_blank_page(width=400,height=400)
    page = writer.add_blank_page(width=400,height=400)
    font = DictionaryObject({NameObject("/Type"):NameObject("/Font"),
                             NameObject("/Subtype"):NameObject("/Type1"),
                             NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    contents = DecodedStreamObject()
    contents.set_data(b"BT /F1 12 Tf 30 200 Td (StoreOps manual) Tj ET")
    page[NameObject("/Contents")] = contents
    buf = BytesIO()
    writer.write(buf)
    parsed = preview(kb, "制度.pdf", buf.getvalue()).raise_for_status().json()
    assert "【第2页】StoreOps manual" in parsed["items"][0]["content"]
    assert "第 1 页" in parsed["warnings"][0]
    writer.encrypt("test-only")
    buf = BytesIO()
    writer.write(buf)
    assert "加密" in preview(kb,"保护.pdf",buf.getvalue()).json()["detail"]
    for name in ["旧版.xls","错误.pdf","损坏.docx","错误.xlsx","文件.exe"]:
        assert preview(kb,name,b"bad").status_code == 422
    assert kb.get(ROOT+"/docs").json()["total"] == 0


def test_split_preserves_markers_and_titles(kb):
    from app.services.knowledge import chunks
    body = "【第2页】" + "折扣审批须经主管签字。" * 1500
    data = preview(kb,"折扣规定.txt",body.encode("gb18030")).raise_for_status().json()
    assert len(data["items"]) == 2
    for doc in data["items"]:
        assert len(doc["content"]) <= 15000
        assert all(s.startswith("【第2页】") and len(s)<=210 for s in chunks(doc["content"]))
    assert preview(kb,"很长.txt",b"x"*150001).status_code == 422

def test_scheduled_switch_expiry_rollback(kb, monkeypatch):
    from datetime import datetime, timedelta
    from app.services import knowledge_versions as kv
    clock = datetime(2026,12,29,12)
    monkeypatch.setattr(kv, "now", lambda: clock)
    docs = ROOT+"/docs"
    path = docs+"/"+str(kb.post(docs,json=DOC).raise_for_status().json()["id"])
    scheduled = dict(DOC,content="蓝莓节折扣只有云杉经理可以审批。",
        starts_at="2026-12-29T13:00",ends_at="2026-12-29T14:00")
    assert kb.put(path,json=dict(scheduled,ends_at="2026-12-29T12:30")).status_code == 422
    kb.put(path,json=scheduled).raise_for_status()
    def hits():
        return kb.get(ROOT+"/search",params={"q":"蓝莓节折扣"}).json()["items"]
    assert kb.get(path).json()["version"]==1
    assert "风铃主管" in hits()[0]["content"]
    assert kb.get(ROOT+"/manage").json()["items"][0]["status"]=="scheduled"
    clock+=timedelta(hours=1)
    assert kb.get(path).json()["version"]==2
    assert "云杉经理" in hits()[0]["content"]
    clock+=timedelta(hours=1)
    assert not hits() and kb.get(path).status_code==404
    assert kb.get(docs).json()["total"]==0
    history=kb.get(path+"/history").json()["items"]
    assert [r["status"] for r in history]==["expired","archived"]
    params={"expected":history[0]["updated_at"]}
    kb.post(path+"/rollback/1",params=params).raise_for_status()
    assert hits()[0]["version"]==3 and "风铃主管" in hits()[0]["content"]
    assert kb.get(path).json()["restored_from"]==1
    assert kb.post(path+"/rollback/2",params=params).status_code==409


def test_group_region_store_visibility(client,db,monkeypatch,any_store):
    import secrets
    from sqlalchemy import select
    from app.auth import provision
    from app.models import Store
    from app.services.knowledge_versions import now
    first=db.get(Store,any_store["id"])
    other=db.scalar(select(Store).where(Store.region!=first.region))
    monkeypatch.setattr(settings,"auth_enabled",True)
    def login(role,value):
        user="kb3_"+secrets.token_hex(4)
        pw=secrets.token_urlsafe(18)
        provision(db,user,pw,role,value)
        token=client.post("/api/auth/login",json=dict(username=user,password=pw)).json()["access_token"]
        return {"Authorization":"Bearer "+token}
    m, another, ops, admin = login("manager",first.id), login("manager",other.id), login("ops",first.region), login("admin","")
    docs=ROOT+"/docs"
    def add(h,title,kind,value,audience="all"):
        d=dict(DOC,title=title,content=title+"专有的折扣审批制度",scope_type=kind,scope_value=value,audience=audience)
        return client.post(docs,headers=h,json=d).raise_for_status().json()["id"]
    local=add(m,"青山店制度","store",first.id)
    regional=add(ops,"星空区域制度","region",first.region)
    hidden=add(admin,"运营内部资料","group","","ops")
    restricted=add(admin,"门店仅运营查阅","store",first.id,"ops")
    try:
        managed=client.get(ROOT+"/manage",headers=m).raise_for_status().json()
        assert restricted not in {row["id"] for row in managed["items"]}
        assert client.get(f"{docs}/{restricted}/history",headers=m).status_code==404
        assert client.delete(f"{docs}/{restricted}",headers=m).status_code==404
        for who,allowed in [(m,{local,regional}),(another,set()),(ops,{local,regional,hidden,restricted})]:
            params={"store_id":first.id,"region":first.region}
            result=client.get(docs,headers=who,params=params).raise_for_status().json()
            assert {r["id"] for r in result["items"]}&{local,regional,hidden,restricted} == allowed
        for path in (f"/docs/{local}",f"/docs/{local}/history",f"/docs/{regional}/history"):
            assert client.get(ROOT+path,headers=another).status_code==404
        assert client.get(f"{docs}/{regional}/history",headers=m).status_code==404
        assert client.delete(f"{docs}/{local}",headers=another).status_code==404
        assert client.post(docs,headers=m,json=dict(DOC,scope_type="store",scope_value=other.id)).status_code==403
        assert local not in {r["id"] for r in client.get(ROOT+"/search",headers=another,params={"q":"青山店制度"}).json()["items"]}
        for who,shop,allowed in [(m,first,True),(another,other,False)]:
            body=dict(query="青山店折扣审批制度有什么规定？",role="manager",scope={"type":"store","value":shop.id},
                      session_id="web-"+secrets.token_hex(6))
            for path in ("/api/qa/ask","/api/workflows/run?local_only=true"):
                response=client.post(path,headers=who,json=body).raise_for_status().json()
                assert ("青山店制度专有" in response["answer_md"]) == allowed
    finally:
        for key in (local,regional,hidden,restricted):
            client.delete(f"{docs}/{key}",headers=admin).raise_for_status()
