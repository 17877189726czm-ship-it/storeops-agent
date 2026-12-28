"""集成自检脚本：打印数据层 / 缓存 / 大模型 / 企业微信配置状态，并在已配置时做一次真实连通性调用。

用法（项目根目录）：
    python scripts/check_integrations.py          # 只检查配置与数据库连通性
    python scripts/check_integrations.py --llm    # 额外发起一次真实的 Dify / 通义千问调用
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from app.cache import cache  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.services.llm import llm_gateway  # noqa: E402
from app.services.metrics import get_latest_date  # noqa: E402


def mask(value: str) -> str:
    if not value:
        return "（未配置）"
    return value[:4] + "****" + value[-4:] if len(value) > 8 else "****"


def main() -> int:
    run_llm = "--llm" in sys.argv
    print("=" * 64)
    print("门店经营智能体 · 集成自检")
    print("=" * 64)

    # 1) 数据层
    print(f"[数据层] backend = {settings.data_backend}")
    print(f"         url     = {settings.resolved_database_url.split('@')[-1] if '@' in settings.resolved_database_url else settings.resolved_database_url}")
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            latest = get_latest_date(db)
            print(f"         连接正常，最新营业日 = {latest}")
    except Exception as exc:  # noqa: BLE001
        print(f"         [错误] 数据库连接失败：{type(exc).__name__}: {exc}")
        print("         提示：DB_BACKEND=auto 时会自动回退 SQLite；如需 MySQL 请检查 MYSQL_USER / MYSQL_PASSWORD / 库是否已创建。")
        return 1

    # 2) 缓存
    info = cache.info()
    print(f"[缓存]   backend = {info['backend']}  redis_configured = {info['redis_configured']}  redis_error = {info['redis_error'] or '无'}")

    # 3) 大模型
    st = llm_gateway.status()
    print(f"[大模型] mode = {st['mode']}  dify_configured = {st['dify_configured']}  dify_mode = {st['dify_mode']}")
    print(f"         DIFY_BASE_URL = {st['dify_base_url'] or '（未配置）'}  DIFY_API_KEY = {mask(settings.dify_api_key)}")
    print(f"         qwen_configured = {st['qwen_configured']}  model = {st['qwen_model']}  key = {mask(settings.dashscope_api_key)}")
    if st["last_error"]:
        print(f"         last_error = {st['last_error']}")

    # 4) 企业微信
    wecom_mode = "webhook（真实推送）" if settings.wecom_webhook_url.strip() else "simulate（模拟推送并留痕）"
    print(f"[企业微信] mode = {wecom_mode}  webhook = {mask(settings.wecom_webhook_url)}")

    # 5) 可选：真实调用一次大模型
    if run_llm:
        if not (st["dify_configured"] or st["qwen_configured"]):
            print("[LLM 实测] 未配置 Dify / 通义千问，跳过（将使用规则兜底）。")
        else:
            print("[LLM 实测] 正在调用 …")
            res = llm_gateway.generate_text("check", "你是连通性测试助手，只回复：OK", "请回复 OK")
            if res is None:
                print(f"          [失败] provider 未返回内容；last_error = {llm_gateway.last_error}")
            else:
                print(f"          [成功] provider = {res.provider}  text = {res.text[:120]!r}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
