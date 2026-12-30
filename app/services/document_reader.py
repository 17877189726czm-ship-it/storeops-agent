"""Isolated, text-only preview of an uploaded document. Never executes macros or formulas."""
import io
import json
import re
import sys
import zipfile
from datetime import date, datetime

MAX_FILE = 10 * 1024 * 1024
MAX_TEXT = 150_000
FORMATS = {"txt", "md", "markdown", "pdf", "docx", "xlsx"}


class InvalidDocument(ValueError):
    pass


def check_archive(data, required):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 2000 or sum(i.file_size for i in entries) > 32 * 1024 * 1024:
            raise InvalidDocument("解压后的文件过大，请拆分或移除图片后重试。")
        if any(i.flag_bits & 1 for i in entries):
            raise InvalidDocument("请提供已解除加密的文件。")
        if required not in archive.namelist():
            raise InvalidDocument("文件内容与扩展名不符，请用 Office 重新另存。")
        if any(i.filename.lower().endswith("vbaproject.bin") for i in entries):
            raise InvalidDocument("暂不支持含宏文件，请另存为无宏文档。")


def word(data, warnings):
    from defusedxml import ElementTree as xml
    path = "word/document.xml"
    check_archive(data, path)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = xml.fromstring(archive.read(path), forbid_dtd=True)
    ns = root.tag.split("}")[0] + "}"
    body = root.find(ns+"body")
    if body is None:
        raise InvalidDocument("无法读取 Word 正文，请检查文档。")
    if root.find(".//"+ns+"drawing") is not None:
        warnings.append("Word 中的图片不参与识别，请核对图中条款。")

    def paragraph(node):
        text = []
        for e in node.iter():
            if e.tag == ns+"t":
                text.append(e.text or "")
            elif e.tag in (ns+"br", ns+"cr", ns+"tab"):
                text.append(" ")
        return "".join(text).strip()

    def blocks(parent):
        for node in parent:
            if node.tag == ns+"p":
                yield paragraph(node)
            elif node.tag == ns+"tbl":
                for i, row in enumerate(node.findall(ns+"tr"), 1):
                    cells = [" ".join(paragraph(p) for p in c.iter(ns+"p")) for c in row.findall(ns+"tc")]
                    if any(cells):
                        yield f"【表格第{i}行】" + " ｜ ".join(cells)
            elif node.tag in (ns+"sdt", ns+"sdtContent", ns+"ins"):
                yield from blocks(node)
    yield from blocks(body)


def excel(data, warnings):
    from openpyxl import load_workbook
    check_archive(data, "xl/workbook.xml")
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) > 40:
            raise InvalidDocument("工作表超过 40 张，请按主题拆分。")
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                warnings.append("已跳过隐藏工作表。")
                continue
            if (sheet.max_row or 0) > 10000 or (sheet.max_column or 0) > 100:
                raise InvalidDocument(f"工作表「{sheet.title}」超过 10000 行或 100 列，请删去空白格式或拆分。")
            headers = None
            for n, row in enumerate(sheet.iter_rows(), 1):
                if n > 10000 or len(row) > 100:
                    raise InvalidDocument("表格过大，请拆分工作表。")
                cells = []
                for cell in row:
                    v = cell.value
                    if cell.data_type == "f":
                        warnings.append("公式按表达式展示，不执行计算。")
                        v = getattr(v, "text", v)
                    elif isinstance(v, (date, datetime)):
                        v = v.isoformat()
                    elif isinstance(v, (float, int)) and "%" in (cell.number_format or ""):
                        v = f"{v*100:.10g}%"
                    cells.append(" ".join(str(v).split()) if v is not None else "")
                if not any(cells):
                    continue
                if headers is None:
                    headers = cells
                    values = " ｜ ".join(cells)
                else:
                    values = " ｜ ".join(
                        f"{headers[i] if i < len(headers) and headers[i] else '列'+str(i+1)}：{v}"
                        for i, v in enumerate(cells) if v)
                yield f"【{sheet.title}·第{n}行】{values}"
    finally:
        book.close()


def pdf(data, warnings):
    from pypdf import PdfReader
    if b"%PDF-" not in data[:1024]:
        raise InvalidDocument("内容不是有效 PDF。")
    book = PdfReader(io.BytesIO(data))
    if book.is_encrypted:
        raise InvalidDocument("PDF 已加密，请先解除密码保护后上传。")
    if len(book.pages) > 200:
        raise InvalidDocument("PDF 超过 200 页，请拆分上传。")
    for i, page in enumerate(book.pages, 1):
        text = page.extract_text().strip()
        if not text:
            warnings.append(f"第 {i} 页未识别到文字，请核对扫描页或图片。")
            continue
        if "\ufffd" in text:
            warnings.append(f"第 {i} 页存在无法解码的字符，请核对。")
        # Join wrapped Chinese lines, keeping numbered clauses and paragraph breaks.
        title, separator, rest = text.partition("\n")
        heading = bool(separator and len(title) < 45 and title.endswith(("标准","办法","制度","规范","口径","指引","流程","手册","规定")))
        body = rest if heading else text
        text = re.sub(r"(?<=[\u3400-\u9fff，、])\s*\n(?!\s*[一二三四五六七八九十]+、)(?=[\u3400-\u9fff])", "", body)
        if heading:
            text = title + "\n" + text
        for line in text.splitlines():
            if line.strip():
                yield f"【第{i}页】{line.strip()}"


def read(data, ext):
    warnings = []
    if not data or len(data) > MAX_FILE:
        raise InvalidDocument("请选择非空文件，每个文件最多 10 MB。")
    if ext not in FORMATS:
        raise InvalidDocument("支持 PDF、DOCX、XLSX、TXT 和 Markdown。")
    if ext in ("docx","xlsx") and data.startswith(b"\xd0\xcf"):
        raise InvalidDocument("检测到旧格式或加密文档，请解密后另存为 DOCX 或 XLSX。")
    if ext in ("txt","md","markdown"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
        lines = text.splitlines()
    else:
        lines = {"docx":word, "xlsx":excel, "pdf":pdf}[ext](data, warnings)
    result, total = [], 0
    for line in lines:
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", line):
            raise InvalidDocument("文件包含不可读字符，请检查编码或换用纯文本。")
        total += len(line) + 1
        if total > MAX_TEXT + 1:
            raise InvalidDocument("提取文字超过 15 万字，请拆分文件后上传。")
        result.append(line.rstrip())
    content = "\n".join(result).strip()
    if not content:
        raise InvalidDocument("没有可提取的正文。扫描件请先做 OCR 文字识别，表格请确认有可见数据。")
    return {"text":content, "warnings":list(dict.fromkeys(warnings))}


if __name__ == "__main__":
    try:
        payload = read(sys.stdin.buffer.read(MAX_FILE+1), sys.argv[1])
    except InvalidDocument as e:
        payload = {"error":str(e)}
    except ImportError:
        payload = {"error":"缺少文档解析组件，请在启动环境安装 requirements.lock 后重启。"}
    except Exception:
        payload = {"error":"无法解析文件，请检查文件是否损坏、被加密或格式不符。"}
    sys.stdout.buffer.write(json.dumps(payload,ensure_ascii=False).encode("utf-8"))
