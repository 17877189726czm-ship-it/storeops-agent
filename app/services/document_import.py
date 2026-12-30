"""Extract editable drafts without writing documents or storing original attachments."""
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore

from fastapi import HTTPException

from .document_reader import FORMATS
from .knowledge import chunks

_slots = BoundedSemaphore(2)
RULES = {
    "指标口径": ("指标口径","计算口径","统计口径","计算公式","营业额","客单价","翻台率","损耗率","转化率"),
    "营销规范": ("营销","折扣","审批","优惠券","促销","会员","打折"),
    "巡店标准": ("巡店","开店","闭店","晨检","卫生检查","消毒"),
    "备货指引": ("备货","采购","安全库存","食材","库存","盘点","补货","报损"),
    "排班指引": ("排班","调班","工时","早班","晚班","考勤","轮班"),
    "规则说明": ("诊断规则","预警","告警","阈值","异常诊断","触发条件"),
    "经营方法": ("复盘","经营分析","提升销量","经营方法","经营策略"),
    "门店制度": ("管理制度","员工手册","奖惩","交接","规章","请假"),
}


def recommend(title, content):
    scores, tags = {}, []
    for category, terms in RULES.items():
        scores[category] = 0
        for term in terms:
            if term in title or term in content:
                scores[category] += (5 if term in title else 0) + min(content.count(term), 3)
                tags.append(term)
    best = max(scores, key=scores.get)
    tags.sort(key=lambda tag:(tag not in title, -content.count(tag)))
    return best if scores[best] else "其他", ",".join(tags[:5])


def parts(text):
    # Keep source markers when a long table row or PDF line spans documents.
    while len(text) > 15000:
        at = max(text.rfind(mark, 9000, 15000) for mark in ("\n","。","；"))
        split = at+1 if at >= 0 else 15000
        prefix = re.match(r"【[^】\n]{1,55}】", text[text.rfind("\n", 0, split)+1:split])
        yield text[:split].strip()
        text = (prefix[0] if prefix else "") + text[split:].lstrip()
    if text.strip():
        yield text.strip()


def preview(filename, data):
    name = filename.replace("\\","/").split("/")[-1].strip()
    title, _, ext = name.rpartition(".")
    ext = ext.lower()
    if ext not in FORMATS or not title.strip():
        raise HTTPException(422,"请上传 PDF、DOCX、XLSX、TXT 或 Markdown。旧版 Office 请先另存为新格式。")
    if not _slots.acquire(blocking=False):
        raise HTTPException(429,"已有文档正在解析，请稍后再试。")
    try:
        worker = Path(__file__).with_name("document_reader.py")
        result = subprocess.run([sys.executable, "-I", str(worker), ext], input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise HTTPException(422, "解析未完成，请拆分文件或另存后重试。")
        parsed = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise HTTPException(422, "文件解析超时，请拆分文件后重试。") from None
    finally:
        _slots.release()
    if "error" in parsed:
        raise HTTPException(422, parsed["error"])
    text = parsed["text"]
    if ext in ("md","markdown"):
        heading = re.search(r"^#\s+(.{1,110})$", text, re.M)
        if heading:
            title = heading.group(1).strip() or title
    if ext == "docx" and 3 <= len(text.splitlines()[0]) <= 48 and not text.startswith("【"):
        candidate = text.splitlines()[0]
        if len(text.splitlines()) > 1 and not re.search("[，。；：]",candidate):
            title = candidate
    category, tags = recommend(title, text)
    drafts = list(parts(text))
    if len(drafts)>10:
        raise HTTPException(422,"正文需要拆成超过 10 篇，请先按章节拆分文件。")
    items = []
    for i, part in enumerate(drafts,1):
        suffix = f"（{i}/{len(drafts)}）" if len(drafts)>1 else ""
        items.append(dict(title=title.strip()[:120-len(suffix)]+suffix, content=part,
                          doc_type=category, tags=tags, source=name[:60],
                          segments=sum(1 for _ in chunks(part))))
    return dict(items=items,warnings=parsed["warnings"],characters=len(text))
