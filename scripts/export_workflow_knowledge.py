"""将内置演示知识逐篇导出为 UTF-8 Markdown，不读取业务库或密钥。"""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge_data import KNOWLEDGE_DOCS


def export(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, doc in enumerate(KNOWLEDGE_DOCS, 1):
        title = doc["title"]
        name = re.sub(r'[^\w（）.-]', '_', title)
        path = folder / f"{index:02d}_{name}.md"
        content = (f"# {title}\n\n类别　{doc['doc_type']}\n\n来源　{doc['source']}\n\n"
                   f"关键词　{doc['tags']}\n\n{doc['content'].strip()}\n")
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    return paths


if __name__ == "__main__":
    print(f"已导出 {len(export(ROOT / 'dify' / 'knowledge'))} 篇演示知识。")
