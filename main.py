"""门店经营智能体 Demo · 启动入口。

在 PyCharm 中直接右键运行本文件（Shift+F10），或命令行执行：
    python main.py
然后浏览器访问 http://127.0.0.1:8000
"""
from __future__ import annotations

import uvicorn

from app.config import settings


def main() -> None:
    print(f"[{settings.app_name}] 启动中：http://{settings.host}:{settings.port}")
    print(f"  数据层：{settings.data_backend}  缓存：{'Redis（已配置）' if settings.redis_url else '进程内 TTL 缓存'}")
    print("  首次启动会自动初始化演示数据（约 5–15 秒），请稍候…")
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
