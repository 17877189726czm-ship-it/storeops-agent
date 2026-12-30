"""Resolve the effective revision before search, including scheduled replacements."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import json

from fastapi import HTTPException
from sqlalchemy import select

from ..models import KnowledgeDoc, KnowledgeVersion, KnowledgeTrash, Store

FIELDS = ("title", "tags", "source", "doc_type", "content")
CST = timezone(timedelta(hours=8))


def now():
    return datetime.now(CST).replace(tzinfo=None)


def scope_for(db, requested=None):
    assigned = db.info.get("scope")
    if assigned:
        return assigned.type, assigned.value
    requested = requested or {}
    if hasattr(requested, "model_dump"):
        requested = requested.model_dump()
    return requested.get("type", "group"), requested.get("value", "")


def can_manage(db, rows):
    assigned = db.info.get("scope")
    if not assigned:
        return True
    account = db.info.get("account")
    # Management exposes the complete history, including unpublished revisions.
    return account is not None and all(
        (assigned.type, assigned.value) == (row.scope_type, row.scope_value)
        and row.audience in ("all", account.role) for row in rows
    )


def check_target(db, kind, value, audience):
    assigned = db.info.get("scope")
    if assigned and (kind, value) != (assigned.type, assigned.value):
        raise HTTPException(403, "仅可维护本账号所属范围的文档")
    if assigned and audience not in ("all", db.info["account"].role):
        raise HTTPException(403, "不能发布仅其他角色可见的制度")
    if kind == "group":
        if value:
            raise HTTPException(422, "集团范围无需指定门店")
    elif kind == "store":
        if not db.get(Store, value):
            raise HTTPException(422, "门店不存在")
    elif kind != "region" or not value or not db.scalar(select(Store.id).where(Store.region == value).limit(1)):
        raise HTTPException(422, "区域不存在")


def snapshot(doc, number=1, *, kind="group", value="", audience="all",
             start=None, end=None, author="原有文档", restored=None, published=None):
    return KnowledgeVersion(doc_id=doc.id, number=number, scope_type=kind, scope_value=value,
        audience=audience, starts_at=start, ends_at=end, author=author, restored_from=restored,
        published_at=published or doc.updated_at,
        snapshot=json.dumps({k:getattr(doc,k) for k in FIELDS}, ensure_ascii=False))


def revisions(db, doc):
    return list(db.scalars(select(KnowledgeVersion).where(KnowledgeVersion.doc_id == doc.id)
                           .order_by(KnowledgeVersion.number.desc()))) or [snapshot(doc)]


def effective(rows, at):
    # A later publication cancels any older plans that had not started when it was issued.
    cutoff = at
    for row in rows:
        if row.starts_at is None or row.starts_at <= cutoff:
            return row if row.ends_at is None or at < row.ends_at else None
        cutoff = min(cutoff, row.published_at)
    return None


def represent(doc, row, active, at, manage):
    status = "active" if row is active else "archived"
    if row.starts_at and row.starts_at > at:
        status = "scheduled"
    elif row.ends_at and row.ends_at <= at:
        status = "expired"
    return SimpleNamespace(id=doc.id, **json.loads(row.snapshot), version=row.number,
        active_version=active.number if active else None, status=status,
        scope_type=row.scope_type, scope_value=row.scope_value, audience=row.audience,
        starts_at=row.starts_at, ends_at=row.ends_at, published_at=row.published_at,
        author=row.author, restored_from=row.restored_from, updated_at=doc.updated_at,
        editable=manage)


def catalog(db, scope=None, *, managing=False, trash=False, only=None):
    kind, value = scope_for(db, scope)
    account = db.info.get("account")
    role = account.role if account else ("manager" if kind == "store" else "ops")
    role = "admin" if not account and not scope and not db.info.get("scope") else role
    region = value if kind == "region" else None
    if kind == "store":
        region = db.scalar(select(Store.region).where(Store.id == value))
    stores = set(db.scalars(select(Store.id).where(Store.region == region))) if kind == "region" else set()
    removed = KnowledgeDoc.id.in_(select(KnowledgeTrash.doc_id))
    stmt = select(KnowledgeDoc).where(removed if trash else ~removed).order_by(KnowledgeDoc.id)
    if only is not None:
        stmt = stmt.where(KnowledgeDoc.id == only)
    docs = list(db.scalars(stmt))
    if not docs:
        return []
    grouped = {}
    for row in db.scalars(select(KnowledgeVersion).where(KnowledgeVersion.doc_id.in_([d.id for d in docs]))
                          .order_by(KnowledgeVersion.number.desc())):
        grouped.setdefault(row.doc_id, []).append(row)
    result = []
    at = now()
    for doc in docs:
        rows = grouped.get(doc.id) or [snapshot(doc)]
        active = effective(rows, at)
        editable = can_manage(db, rows)
        if managing:
            if editable:
                result.append(represent(doc, rows[0], active, at, True))
            continue
        if not active or active.audience not in ("all", role) and role != "admin":
            continue
        target = active.scope_value
        allowed = (active.scope_type == "group" or
                   active.scope_type == "region" and target == region or
                   active.scope_type == "store" and (target in stores or (kind == "store" and target == value)))
        if allowed:
            result.append(represent(doc, active, active, at, editable))
    return result
