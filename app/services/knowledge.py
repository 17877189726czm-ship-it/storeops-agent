"""离线分段检索：BM25 + 潜在语义向量 + 领域重排。"""
from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache

import numpy as np

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KnowledgeDoc, KnowledgeTrash
from .knowledge_versions import catalog

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM = re.compile(r"[a-zA-Z0-9_.%]+")
_PUNCT = re.compile(r"[\s，。、；：（）()“”\"'！？!?·\-—…]+")

DOC_TYPE_ORDER = ["指标口径", "规则说明", "巡店标准", "营销规范", "排班指引", "备货指引", "经营方法"]


def tokenize(text: str) -> list[str]:
    """中文按字二元组、英文数字按词切分；单字查询也保留单字以提升召回。"""
    tokens: list[str] = []
    for run in _CJK_RUN.findall(text or ""):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    tokens.extend(m.lower() for m in _ALNUM.findall(text or ""))
    return tokens


# 同义词仅参与检索，不改变引用原文。
ALIASES = {"人均消费":"客单价", "每单金额":"客单价", "实收":"营业额", "打折":"折扣",
           "收档":"闭店", "打烊":"闭店", "开档":"开店", "盘点原料":"库存",
           "叫货":"备货", "加派人手":"高峰支援", "打折报批":"折扣审批", "报损率":"损耗率",
           "访问范围":"数据权限", "来客数":"客流", "怎么算":"计算口径", "如何计算":"计算口径"}


def chunks(text, size=210):
    """按段落、句子切分，超长句保留短重叠。"""
    for line in text.splitlines():
        line = line.strip()
        marker = re.match(r"【(?:第[0-9]+页|[^】]{0,40}第[0-9]+行)】", line)
        prefix = marker[0] if marker and len(marker[0]) < size // 2 else ""
        limit = size - len(prefix)
        part = ""
        for sentence in re.split(r"(?<=[。！？；])", line[len(prefix):]):
            if len(part) + len(sentence) > limit and part:
                yield prefix + part
                part = ""
            while len(sentence) > limit:
                yield prefix + sentence[:limit]
                sentence = sentence[max(1, limit - 24):]
            part += sentence
        if part:
            yield prefix + part


def expand(text):
    return text + " " + " ".join(v for k,v in ALIASES.items() if k in text)


@lru_cache(maxsize=4)
def build_index(corpus):
    items, counts = [], []
    headlines = {}
    for doc_id, title, tags, content in corpus:
        title_tokens = tokenize(title + " " + tags)
        headlines[doc_id] = frozenset(title_tokens)
        for i, body in enumerate(chunks(content), 1):
            tokens = tokenize(body)
            items.append((doc_id, i, body, frozenset(tokens)))
            counts.append(Counter(tokens * 2 + title_tokens))
    n = len(items)
    if not n:
        return None
    df = Counter(t for row in counts for t in row)
    vocab = {term:i for i,term in enumerate(df)}
    idf = np.array([math.log((n + 1) / (df[t] + .5)) for t in vocab])
    lengths = np.array([sum(row.values()) for row in counts])
    norms = 1.5 * (.25 + .75 * lengths / max(1, lengths.mean()))
    # 文档间共现矩阵分解，保留最多 32 个潜在语义方向。限制大语料内存。
    projection = dense = None
    if n <= 768 and n * len(vocab) <= 4_000_000:
        matrix = np.zeros((n, len(vocab)))
        for i, row in enumerate(counts):
            for t, f in row.items():
                matrix[i, vocab[t]] = (1 + math.log(f)) * idf[vocab[t]]
        try:
            values, u = np.linalg.eigh(matrix @ matrix.T)
            keep = np.where(values > 1e-8)[0][-min(32, max(1, n // 2)):]
            projection = matrix.T @ (u[:, keep] / np.sqrt(values[keep]))
            dense = matrix @ projection
            dense /= np.maximum(np.linalg.norm(dense, axis=1, keepdims=True), 1e-9)
        except np.linalg.LinAlgError:
            projection = dense = None
    # 在小语料索引内预计算词项贡献，限制缓存占用。大语料仍按查询计算。
    weights = None
    if n * len(vocab) <= 250_000:
        weights = np.zeros((len(vocab), n))
        for i, row in enumerate(counts):
            for token, freq in row.items():
                j = vocab[token]
                weights[j, i] = idf[j] * freq * 2.5 / (freq + norms[i])
        weights.flags.writeable = False
    return items, counts, vocab, idf, norms, projection, dense, headlines, weights


def active_docs():
    return select(KnowledgeDoc).where(KnowledgeDoc.id.not_in(select(KnowledgeTrash.doc_id)))


def search_docs(db: Session, query: str, doc_type: str | None = None, top_k: int = 3, *, scope=None, records=None) -> list[dict]:
    rows = catalog(db, scope) if records is None else records
    docs = {d.id:d for d in rows if not doc_type or doc_type==d.doc_type}
    if not docs or top_k <= 0:
        return []
    if not query.strip():
        return list_docs(db, doc_type, records=rows)[:top_k]
    idx = build_index(tuple((d.id, d.title, d.tags, d.content) for d in docs.values()))
    if not idx:
        return []
    items, counts, vocab, idf, norms, projection, dense, headlines, weights = idx
    expanded = expand(query)
    terms = set(tokenize(expanded)) & vocab.keys()
    if not terms:
        return []
    bm = np.zeros(len(items))
    vector = np.zeros(len(vocab))
    for t in sorted(terms):
        j = vocab[t]
        if weights is None:
            tf = np.array([row[t] for row in counts])
            bm += idf[j] * tf * 2.5 / (tf + norms)
        else:
            bm += weights[j]
        vector[j] = idf[j]
    cosine = np.zeros(len(items))
    if projection is not None:
        q = vector @ projection
        cosine = dense @ q / max(np.linalg.norm(q), 1e-9)
    # 双路候选，按正文证据及标题标签覆盖重排。每篇只返回最相关段落。
    candidates = set(np.argsort(-bm)[:40]) | set(np.argsort(-cosine)[:40])
    ranked = []
    peak = max(bm.max(), 1e-9)
    focus = [t for t in ("开店", "闭店", "营业中", "客单价", "损耗率", "翻台率", "转化率",
                         "安全库存", "早班", "晚班", "折扣", "权限") if t in expanded]
    for i in sorted(candidates):
        doc_id, number, text, body_tokens = items[i]
        doc = docs[doc_id]
        if bm[i] <= 0 and cosine[i] < .55:
            continue
        body = terms & body_tokens
        headline = terms & headlines[doc_id]
        score = (.40 * bm[i] / peak + .22 * max(0., cosine[i])
                 + .20 * len(body) / len(terms) + .18 * len(headline) / len(terms))
        if focus and any(t in text for t in focus):
            score += .25
        ranked.append(dict(version=doc.version, scope_type=doc.scope_type, scope_value=doc.scope_value, id=doc.id, doc_type=doc.doc_type, title=doc.title, tags=doc.tags,
                           content=doc.content, snippet=text, source=doc.source, chunk_id=f"{doc.id}:{number}",
                           score=round(float(score), 4), bm25=round(float(bm[i]), 4),
                           cosine=round(float(cosine[i]), 4), retrieval="hybrid" if dense is not None else "bm25"))
    result, seen = [], set()
    for hit in sorted(ranked, key=lambda x: -x["score"]):
        if result and hit["score"] < result[0]["score"] * .48:
            break
        if hit["id"] not in seen:
            result.append(hit)
            seen.add(hit["id"])
        if len(result) >= top_k:
            break
    return result


def list_docs(db: Session, doc_type: str | None = None, q: str | None = None, *, records=None) -> list[dict]:
    """知识库列表：不带关键词时按类型顺序展示全部文档。"""
    docs = [d for d in (catalog(db) if records is None else records) if not doc_type or d.doc_type==doc_type]
    if q and q.strip():
        ranked = search_docs(db, q.strip(), doc_type=doc_type, top_k=len(docs) or 10, records=docs)
        # 库管理还要支持单字、文件名、来源和精确词检索，不能只依赖段落排名。
        term = q.strip().casefold()
        matches = [d for d in docs if any(term in text.casefold() for text in
                   (d.title, d.source, d.tags, d.content))]
        by_id = {r["id"]: r for r in ranked}
        exact = [by_id.pop(d.id, None) or dict(id=d.id, title=d.title, source=d.source,
                 doc_type=d.doc_type, tags=d.tags, content=d.content,
                 snippet=d.content[:120], score=None) for d in matches]
        return exact + list(by_id.values())
    type_rank = {t: i for i, t in enumerate(DOC_TYPE_ORDER)}
    docs.sort(key=lambda d: (type_rank.get(d.doc_type, 99), d.id))
    return [
        {
            "id": d.id, "doc_type": d.doc_type, "title": d.title, "tags": d.tags,
            "content": d.content, "snippet": d.content[:120] + "…", "source": d.source, "score": None,
        }
        for d in docs
    ]
