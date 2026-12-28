import json
import re


def only_metadata(title, body):
    def normalize(s):
        s = re.sub(r"^\d+[_-]", "", s.strip())
        s = re.sub(r"\.md$", "", s, flags=re.I)
        return re.sub(r"[\s_/#《》*]", "", s)

    for line in body.splitlines():
        line = line.strip()
        if not line or normalize(line) == normalize(title):
            continue
        if not re.match(r"^(类别|来源|关键词)(?:\s|[:：])", line):
            return False
    return True


def main(result):
    def reply(status, message, evidence=""):
        return {"status": status, "message": message, "evidence": evidence}

    if isinstance(result, str):
        try:
            result = json.loads(result)["records"]
        except (ValueError, TypeError, KeyError):
            return reply("error", "检索服务返回异常，请稍后重试。")
    if not isinstance(result, list):
        return reply("error", "检索结果格式异常，请检查知识检索节点的 result 变量。")
    if not result:
        return reply("empty", "未检索到相关条款，请补充制度名称或业务关键词。")

    blocks = []
    seen = set()
    filtered = False
    for row in result:
        if not isinstance(row, dict):
            continue
        body = row.get("content")
        if not isinstance(body, str) or not body.strip():
            continue
        meta = row.get("metadata")
        meta = meta if isinstance(meta, dict) else {}
        names = (meta.get("document_name"), row.get("title"), row.get("document_name"))
        title = next((s.strip() for s in names if isinstance(s, str) and s.strip()), "")
        body = body.strip()
        if not title or (title, body) in seen:
            continue
        if only_metadata(title, body):
            filtered = True
            continue
        seen.add((title, body))
        blocks.append(f"[{len(blocks)+1}] 《{title}》\n{body}")
        if len(blocks) == 3:
            break
    if not blocks and filtered:
        return reply("empty", "仅检索到文档信息，未找到具体条款。请补充业务场景或制度关键词。")
    if not blocks:
        return reply("error", "检索结果缺少有效正文或文档名，请检查知识库分段与来源。")
    return reply("ok", "", "\n\n".join(blocks))
