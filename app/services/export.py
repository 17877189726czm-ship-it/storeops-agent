"""导出工具：生成带 UTF-8 BOM 的 CSV / Markdown 附件响应（中文文件名兼容各浏览器）。"""
from __future__ import annotations

import csv
import io
import re
from urllib.parse import quote

from fastapi import Response

MEDIA_CSV = "text/csv; charset=utf-8"
MEDIA_MD = "text/markdown; charset=utf-8"


def clean_filename(name: str, fallback: str = "export") -> str:
    """去掉文件系统/响应头不允许的字符，并限制长度。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "")).strip(" ._")
    return (cleaned or fallback)[:100]


def attachment_response(content: bytes | str, *, filename: str, media_type: str) -> Response:
    """构造附件下载响应：ASCII 回退名 + RFC 5987 UTF-8 文件名。"""
    filename = clean_filename(filename)
    if isinstance(content, str):
        content = content.encode("utf-8")
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename).strip("._") or "export"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
    }
    return Response(content=content, media_type=media_type, headers=headers)


def csv_bytes(rows: list[list[object]]) -> bytes:
    """二维数组 → CSV 字节（UTF-8 BOM + CRLF，Excel 直接打开中文不乱码）。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    for row in rows:
        writer.writerow(["" if cell is None else cell for cell in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def markdown_table(columns: list[dict], rows: list[dict]) -> str:
    """把问数表格（columns/rows 字典结构）转成 Markdown 表格。"""
    if not columns:
        return ""

    def cell(value: object) -> str:
        return str("" if value is None else value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")

    keys = [str(c.get("key", "")) for c in columns]
    labels = [cell(c.get("label", c.get("key", ""))) for c in columns]
    lines = [
        "| " + " | ".join(labels) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(cell(row.get(k, "")) for k in keys) + " |")
    return "\n".join(lines)
