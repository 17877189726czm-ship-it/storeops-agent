# 20B · Windows 一键启动与安全停止

## 本机切换验收

旧版 17C 正常退出，20B 云端模式启动后五项本机检查正常。重复启动被拦截，Stop 释放端口，重复停止无副作用。重新启动后，20,160 条日指标的门店、日期与营业额摘要一致。运行 `python scripts/check_strict_live.py --phase17c` 可复查 8018。两组 S0145 绑定均通过本店问数和排班检查，S0013 越权请求被拒绝，知识库返回折扣审批条款与来源。此次未通过浏览器验证 Dify 完整对话。

## 日常使用

在项目根目录双击入口。一次运行一种模式，保持启动窗口打开。等待 Uvicorn 显示运行地址后再打开网页。

| 入口 | 用途 |
| --- | --- |
| [StoreOps-Local.cmd](../../StoreOps-Local.cmd) | [8020 本地演示](http://127.0.0.1:8020/?mode=local#qa)，使用 data/phase20b/local.db，首次生成演示数据，无登录，仅限本机。日期随首次初始化变化 |
| [StoreOps-Cloud.cmd](../../StoreOps-Cloud.cmd) | [8017 经营问数](http://127.0.0.1:8017/?mode=chatflow#qa)，沿用 S0145 和 17C 快照。账号 demo15a，临时密码看启动窗口，每次启动都会更新 |
| [StoreOps-Status.cmd](../../StoreOps-Status.cmd) | 本地模式检查 8020。云端模式或无托管实例时，探测 Web、MySQL、Redis、网关和 ngrok 本机映射。探测失败返回非零退出码 |
| [StoreOps-Stop.cmd](../../StoreOps-Stop.cmd) | 请求当前项目的 20B 实例退出，等待释放端口。重复点击不会接管旧版服务 |

云端模式会用本地演示数据验证账号与越权拦截。配置知识库时会调用知识库做一次检索。ngrok 为 8018 严格网关开启公网 HTTPS 隧道，启动器用匿名请求确认返回 401。请核对终端的 API_BASE_URL 与 Dify 15A 工作流中的值。地址变化时，在 Dify 更新并发布该副本后再测试。企业微信仍为模拟模式。不要分享含密码的终端截图。

## 从旧版切换一次

1. 在项目目录运行 `python scripts/storeops.py check-config`。这会检查 WSL 中的 Redis 文件、MySQL 程序、快照、账号和配置，允许旧服务继续运行。它不验证云端令牌有效性。
2. 准备切换时，在旧 ngrok 和 19C 监控各自的终端按 Ctrl+C。等待退出。再在新终端运行下方两条命令，第一条只核对旧版进程，核对成功后才运行第二条。若控制台校验失败，回到原 17C 终端正常退出。不要强杀数据库或按端口批量结束进程。

   ```powershell
   python scripts/stop_phase17c.py
   python scripts/stop_phase17c.py --stop
   ```

3. 双击 Cloud。它会自动检查端口和监控锁，再启动 Redis 16380、MySQL 13317、网关 8018、ngrok 4040、Web 8017 和每 30 秒一次的 19C 巡检。无需另开监控或隧道。打开 `data/phase19c/index.html` 查看巡检结果。
4. 用 Status 确认五项正常。在 Web 查询「S0145 在 2026 年 12 月 17 日的营业额」，预期 5,682.49 元。查询同日 S0013 时预期拒绝。Status 只反映本机状态，实际问数用于验证云端链路。
5. 用 Stop 等待端口释放，再启动 Cloud 确认仍能登录。若需要回退，先 Stop，按 [17C 手动启动](PHASE17C.md) 恢复。

## 新电脑

用 Windows PowerShell 进入项目根目录，推荐 Python 3.13。新克隆默认使用 Local，仓库不含个人密钥、原始快照和数据库凭据。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/storeops.py check
.\StoreOps-Local.cmd
```

入口按 STOREOPS_PYTHON、项目 .venv、本机 D:\Miniconda3\python.exe、PATH 中的 python 顺序选解释器。STOREOPS_PYTHON 应填写可执行文件完整路径，不含引号。自定义 MySQL 路径用 STOREOPS_MYSQLD，默认 D:\musql\bin\mysqld.exe。双击入口需要操作系统可见的环境变量。

Cloud 还需 Windows、WSL Ubuntu、英文路径的 TEMP、MySQL 8、data/redis17b、data/ngrok/ngrok.exe 及本机授权、data/local_workflow.db、data/phase15a.db、.env 和 .env.dify-strict。迁移已有库时须在停服后同时保留 data/phase17c 数据及其 credentials.json。缺少凭据时停止并恢复配套备份。不要将这些文件加入 Git。

## 停止与排错

- `python scripts/storeops.py check --cloud` 用于停服后的启动预检，包含端口及监控锁。现有服务占用端口会阻止启动。脚本不会自动关闭它们。
- 会话由操作系统文件锁和随机编号识别。Stop 只创建对应编号的停止请求，不根据 PID、进程名或端口终止程序。启动过程中收到请求时，当前初始化或网络检查可能需要先结束。
- 正常退出会等待 Web 和巡检结束，关闭自启的隧道、网关及调度器，沿用 17C 关闭数据服务并保留 MySQL 数据。等待超时后停止请求仍有效。请检查启动窗口，不要直接关窗、删除锁或删除数据库。异常断电后不会自动接管残留进程。
- 监控和会话文件在 data 下，不入库。Local 与 Cloud 共用一个管理锁。旧 17C 模式不持有这个锁，仍按上方旧版流程退出。
- 自动化调用使用 `python scripts/storeops.py start`、`start --cloud`、`status`、`stop`。云端启动需要交互终端。通过 CMD 运行时可设 STOREOPS_NO_PAUSE=1 禁止暂停。
