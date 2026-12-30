"""知识库维护，账号权限由全局登录校验和文档范围共同决定。"""
from datetime import datetime
from threading import RLock
from typing import Literal
import json
from ..services import knowledge_versions as kv

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from ..services.document_reader import MAX_FILE
from ..services.document_import import preview
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..cache import cache
from ..database import get_db
from ..models import KnowledgeDoc, KnowledgeTrash, KnowledgeVersion
from ..services.knowledge import active_docs, build_index

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
_write_lock = RLock()


@router.post("/preview")
async def preview_upload(request: Request, filename: str = Query(min_length=1, max_length=255)):
    if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
        raise HTTPException(415, "请以文件形式上传")
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > MAX_FILE:
            raise HTTPException(413, "每个文件最多 10 MB，请拆分后重试。")
        data.extend(block)
    return await run_in_threadpool(preview, filename, bytes(data))


class Document(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    doc_type: str = Field(min_length=1, max_length=20)
    source: str = Field(min_length=1, max_length=60)
    tags: str = Field(default="", max_length=200)
    content: str = Field(min_length=1, max_length=15000)

    scope_type: Literal["group","region","store"] = "group"
    scope_value: str = Field(default="",max_length=80)
    audience: Literal["all","manager","ops"] = "all"
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("starts_at","ends_at")
    @classmethod
    def local_time(cls, t):
        return t.astimezone(kv.CST).replace(tzinfo=None) if t and t.tzinfo else t

    @field_validator("title","doc_type","tags","source","content","scope_value")
    @classmethod
    def check_text(cls, value):
        if any(ord(c) < 32 and c not in "\t\r\n" for c in value):
            raise ValueError("请使用纯文本文档")
        return value

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, value):
        return ",".join(dict.fromkeys(t.strip() for t in value.replace("，", ",").split(",") if t.strip()))


class ImportBatch(BaseModel):
    items: list[Document] = Field(min_length=1, max_length=10)


def _save(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "文档状态已变化，请刷新后重试") from None
    build_index.cache_clear()
    cache.invalidate_prefix("overview:")


def _check_titles(db, entries, skip=None):
    rows = db.execute(active_docs().with_only_columns(KnowledgeDoc.id, KnowledgeDoc.title))
    # Scope is immutable throughout a document's history.
    bindings = {r.doc_id:(r.scope_type,r.scope_value) for r in db.scalars(
        select(KnowledgeVersion).where(KnowledgeVersion.number == 1))}
    existing = {(bindings.get(key, ("group","")), name.strip().casefold()) for key,name in rows if key != skip}
    for item in entries:
        key = ((item.scope_type,item.scope_value), item.title.casefold())
        if key in existing:
            raise HTTPException(409, f"《{item.title}》在该范围已存在。请改名，或打开原文档编辑。")
        existing.add(key)


def _get(db, doc_id, expected=None, trash=False):
    stmt = select(KnowledgeDoc) if trash else active_docs()
    doc = db.scalar(stmt.where(KnowledgeDoc.id == doc_id).with_for_update())
    if not doc:
        raise HTTPException(404, "文档不存在或无权访问")
    rows = kv.revisions(db, doc)
    if not kv.can_manage(db, rows):
        raise HTTPException(404, "文档不存在或无权访问")
    if expected and doc.updated_at != expected:
        raise HTTPException(409, "其他人已更新这篇文档，请复制你的修改并重新打开原文核对")
    return doc, rows


def _validate(db, item):
    kv.check_target(db, item.scope_type, item.scope_value, item.audience)
    if item.ends_at and item.ends_at <= max(item.starts_at or kv.now(), kv.now()):
        raise HTTPException(422, "失效时间必须晚于当前时间和生效时间")


def _append(db, doc, item, number, restored=None):
    account = db.info.get("account")
    db.add(kv.snapshot(doc, number, kind=item.scope_type, value=item.scope_value,
        audience=item.audience, start=item.starts_at, end=item.ends_at,
        author=account.username if account else "本地演示", restored=restored, published=kv.now()))


def _insert(db, items):
    with _write_lock:
        for item in items:
            _validate(db,item)
        _check_titles(db, items)
        docs = [KnowledgeDoc(**item.model_dump(include=set(kv.FIELDS))) for item in items]
        db.add_all(docs)
        db.flush()
        for doc,item in zip(docs,items):
            _append(db,doc,item,1)
        _save(db)
        return [{"id": d.id, "title": d.title, "version":1} for d in docs]


@router.post("/docs", status_code=201)
def create(payload: Document, db: Session = Depends(get_db)):
    return _insert(db, [payload])[0]


@router.post("/import", status_code=201)
def import_text(payload: ImportBatch, db: Session = Depends(get_db)):
    return {"items": _insert(db, payload.items)}


def _publish(db, doc, rows, payload, restored=None):
    previous = rows[0]
    if (previous.scope_type,previous.scope_value) != (payload.scope_type,payload.scope_value):
        raise HTTPException(422, "不能跨范围转移历史文档，请另建文档")
    _validate(db,payload)
    _check_titles(db,[payload],skip=doc.id)
    if previous not in db:
        db.add(previous)
    for field in kv.FIELDS:
        setattr(doc,field,getattr(payload,field))
    doc.updated_at = datetime.now()
    _append(db,doc,payload,previous.number+1,restored)
    _save(db)
    return {"id":doc.id, "title":doc.title, "version":previous.number+1}


@router.put("/docs/{doc_id}")
def update(doc_id: int, payload: Document, expected: datetime | None = Query(None),
           db: Session = Depends(get_db)):
    with _write_lock:
        doc,rows = _get(db, doc_id, expected)
        return _publish(db,doc,rows,payload)


@router.get("/manage")
def manage(db: Session = Depends(get_db)):
    return {"items":[vars(d) for d in kv.catalog(db,managing=True)]}


@router.get("/docs/{doc_id}/history")
def history(doc_id: int, db: Session = Depends(get_db)):
    doc,rows = _get(db,doc_id)
    at = kv.now()
    current = kv.effective(rows,at)
    items = []
    for row in rows:
        data = vars(kv.represent(doc,row,current,at,True))
        if row is not rows[0] and data["status"]=="scheduled":
            data["status"]="archived"
        items.append(data)
    return {"items":items}


@router.post("/docs/{doc_id}/rollback/{number}")
def rollback(doc_id: int, number: int, expected: datetime, db: Session = Depends(get_db)):
    with _write_lock:
        doc,rows = _get(db,doc_id,expected)
        old = next((r for r in rows if r.number==number),None)
        if not old:
            raise HTTPException(404,"版本不存在")
        payload = Document(**json.loads(old.snapshot), scope_type=old.scope_type,
                           scope_value=old.scope_value, audience=old.audience)
        return _publish(db,doc,rows,payload,number)


@router.delete("/docs/{doc_id}")
def remove(doc_id: int, expected: datetime | None = Query(None), db: Session = Depends(get_db)):
    with _write_lock:
        _get(db, doc_id, expected)
        db.add(KnowledgeTrash(doc_id=doc_id))
        _save(db)
        return {"id": doc_id}


@router.get("/trash")
def trash(db: Session = Depends(get_db)):
    removed = {r.doc_id:r.deleted_at for r in db.scalars(select(KnowledgeTrash))}
    return {"items":sorted([dict(id=d.id,title=d.title,deleted_at=removed[d.id])
            for d in kv.catalog(db,managing=True,trash=True) if d.id in removed],
            key=lambda d:d["deleted_at"],reverse=True)}


@router.post("/trash/{doc_id}/restore")
def restore(doc_id: int, db: Session = Depends(get_db)):
    with _write_lock:
        doc,rows = _get(db,doc_id,trash=True)
        row = db.get(KnowledgeTrash,doc_id,with_for_update=True)
        if not row:
            raise HTTPException(404,"回收站中没有这篇文档")
        _check_titles(db,[kv.represent(doc,rows[0],None,kv.now(),True)],skip=doc_id)
        doc.updated_at = datetime.now()
        db.delete(row)
        _save(db)
        return {"id": doc.id, "title": doc.title}
