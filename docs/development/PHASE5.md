# 第五阶段验收

## 启动独立演示

在项目根目录的 PowerShell 交互终端运行以下命令。

```powershell
D:\Miniconda3\python.exe scripts/start_phase5.py
```

打开[本机登录页](http://127.0.0.1:8015/?mode=local#overview)，使用终端当次显示的账号和随机密码。此脚本使用独立的 `data/phase5_日期.db`，生成 240 家门店、84 天的数据。同日重启保留业务记录，更新三个演示密码并撤销旧登录。脚本仅监听本机，关闭外部模型、工具密钥、推送、同步、定时任务。默认使用内存缓存，如需 Redis，在启动前把环境变量 `PHASE5_REDIS_URL` 指向自己的测试实例。管理员可在 `/api/meta` 返回的 cache 字段核对后端和计数。

| 账号 | 数据范围 | 可用功能 |
| --- | --- | --- |
| manager | S0001 | 本店总览、问数、诊断与采纳、排班备货、复盘、知识库 |
| ops | S0001 所属区域 | 区域总览、问数、诊断与采纳、区域内门店排班备货、区域复盘、知识库 |
| admin | 全部 | 可切换演示视角，管理规则、同步、任务和推送，读取全局统计及运行记录 |

区域和店长账号只可生成及读取与账号范围完全匹配的复盘。登录后角色与范围由服务端校验。问数可只提交 query，显式提交不匹配的 role 或 scope 会收到 403。不同账号共用相同会话编号时，问数上下文、重置及反馈相互隔离。知识库为全员共享，未实现文档分级。

## 为主服务启用认证

兼容旧演示，主服务默认 `AUTH_ENABLED=false`。旧启动器 `start_local_workflow.py` 固定使用免登录的独立演示库。请勿公开免登录服务，也不要让免登录进程与认证服务共享业务库。

确认主服务数据库及门店资料后，将项目 .env 的 `AUTH_ENABLED` 设为 true，使用同一个 Python 环境创建账号并重启主服务。首次初始化会新增 auth_accounts 和 auth_sessions 两张表。脚本使用当前数据库。以下为示例，请按实际门店和区域取值。

```powershell
python scripts/manage_account.py create owner --role admin
python scripts/manage_account.py create east --role ops --value 华东
python scripts/manage_account.py create shop01 --role manager --value S0001
```

密码在终端隐藏输入，长度 12 至 256 个字符。可用 `python scripts/manage_account.py disable shop01` 停用账号。使用 `python scripts/manage_account.py reset shop01 --role manager --value S0001` 会同时重设密码和范围、重新启用账号并撤销原会话。

- 登录使用 POST /api/auth/login，提交 username 和 password。后续请求使用 Authorization 头和 Bearer 令牌，GET /api/auth/me 查看身份，POST /api/auth/logout 注销当前会话。
- 页面仅在内存中保留令牌，刷新后需重新登录。服务端默认 480 分钟到期，使用 AUTH_SESSION_MINUTES 调整。密码使用独立随机盐和 PBKDF2-HMAC-SHA256，600000 次迭代，参数参考 [OWASP 密码存储指南](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html#pbkdf2)。服务端保存令牌摘要。登录频率限制为单进程每分钟同来源 30 次、总计 300 次，反向代理场景应另行配置。
- /api/tools/* 沿用独立的工具密钥及固定范围，用户令牌不能替代工具密钥。对外接入前请轮换曾出现在截图中的密钥。未配置密钥时工具接口拒绝调用。
- 当前是本地账号认证。未联调企业统一登录、多进程限流、生产 HTTPS 入口或生产数据库。

## 缓存与并发验证

总览及诊断聚合结果有效期 30 秒。Redis 键包含 CACHE_NAMESPACE、数据库标识和认证模式。聚合缓存切换版本后旧数据自然过期。总览区分是否包含集团统计，同一进程对相同热点键合并计算。Redis 连接失败后当前进程回退到最多 5000 项的内存缓存，恢复 Redis 后需重启。多进程降级期间各自缓存独立，问数会话不保证跨进程连续。

```powershell
python -m pytest -p no:cacheprovider --tb=short
python scripts/bench_phase5.py
```

第二个命令创建临时 SQLite 数据库和本机 HTTP 服务，完成后关闭。指定 PHASE5_REDIS_URL 可测试独立 Redis，未指定时使用内存。报告写入 eval/reports。压测使用 12 个并发工作线程，轮流使用三种身份请求 /api/overview，每次检查响应状态、门店编号、门店数量、日期、营业额与受限账号的集团统计可见性。登录和数据准备耗时不计入。

| 缓存与场景 | 核验请求数 | 每秒请求数 | P95 毫秒 |
| --- | ---: | ---: | ---: |
| Redis 7 冷缓存 | 240 | 47.64 | 297.75 |
| Redis 7 热缓存 | 240 | 191.22 | 119.04 |
| Redis 7 失效后同店 | 60 | 240.44 | 74.57 |
| 内存冷缓存 | 240 | 46.41 | 323.76 |
| 内存热缓存 | 240 | 227.95 | 98.13 |
| 内存失效后同店 | 60 | 209.18 | 116.90 |

Redis 原始报告（本地生成文件，未随包分发） · 内存原始报告（本地生成文件，未随包分发） · [权限与缓存测试](../../tests/test_phase5.py)

本机全量测试 274 项通过，其中新增 22 项。独立 Chrome 无头测试验证三个角色登录、总览与退出，并验证店长和区域运营的本地工作流问数、排班选项、复盘生成和诊断页。实测只代表本机单进程、SQLite、模拟数据下的经营总览读取性能。未测试生产 MySQL、跨主机网络、云端 Dify、真实模型、企业微信推送和持续写入压力。
