# 运行与排查

| 症状 | 先检查 |
| --- | --- |
| 8020 打不开 | 在项目根目录运行 StoreOps-Status.cmd。端口被其他应用占用时不要强杀进程。 |
| 问昨天没有数据 | 对照页面数据截止日，改用明确日期。演示库首次启动后会复用。 |
| 门店超出范围 | 核对页面角色及所属区域。切换角色后重新提问，不要绕过范围校验。 |
| 云端无法导入 | 对照[工作流说明](dify.md)核对插件、模型、服务地址和权限映射。 |
| 未看到桌面窗口 | 服务启动成功后手动打开[本地页](http://127.0.0.1:8020/?mode=local#qa)。 |

## 上线前隔离联调

2026-12-30 08:56:52（北京时间）在本机 PowerShell 完成隔离联调，结果通过。验收项目 `storeops-check-1633297d3057` 已清理。Docker Compose、MySQL、Redis 跨进程会话与过期时间、HTTP 鉴权、跨店拒绝、登出失效和问答日志均通过检查。使用临时生成的经营数据，未部署到生产服务器。

| 角色与问题 | 解析和回答 | 单次端到端耗时 |
| --- | --- | ---: |
| 区域负责人查询昨日营业额最低门店 | 按脚本指定走本地规则 | 36 毫秒 |
| 店长查询本店昨日营业额 | 两步均由 Dify 完成 | 12.315 秒 |

两次查询的营业日、店名与金额均已核对。每条链路仅测一次，不能据此估计平均值或 P95。店长耗时包含完整 HTTP 请求，未单独测量模型解析和解读。原始报告位于 `eval/reports/stack-acceptance.json`，新脚本在下次运行前会将通过的报告按 UTC 时间另存。

离线回归通过 606/608，端口冲突保护和 Uvicorn 协作停止受 Windows 10013 限制。新增 9 个测试通过，覆盖 MySQL 建表语句编译、数据库和缓存异常、登录与退出、模拟 Dify 返回、拒绝降级与验收脚本流程。离线检查不代表远程服务已连通。

在有 Docker Desktop 引擎访问权限的 PowerShell 中执行以下命令。无需复制配置文件或提供数据库密码。

~~~powershell
# 在仓库根目录执行
.\.venv\Scripts\python.exe scripts\accept_stack.py
~~~

[验收脚本](../scripts/accept_stack.py) 使用[独立配置](../compose.acceptance.yaml)和随机项目名，在临时容器中构建应用、启动 MySQL 8.4 和 Redis 7。仅使用生成的 24 家店、42 天数据，不占用主机端口。仅清理本次验收的容器和匿名卷。不要将此配置用于生产持久化。

- 脚本从环境变量或项目 .env 读取 DIFY_BASE_URL、DIFY_API_KEY、DIFY_APP_TYPE。配置 HTTPS 地址和密钥后，脚本会把合成的门店问题和经营事实发送至该 Dify 应用，可能产生模型调用费用。使用支持 task、query、context 的问数应用。没有对应配置时仍验收本地链路。
- [业务探针](../scripts/stack_probe.py) 通过容器内 HTTP 检查就绪状态、未登录拦截、店长跨店拒绝、区域排名、单店营业额、问答日志、跨进程 Redis 会话及过期时间、登出失效。日期、门店和金额均与临时 MySQL 比对。更新后的探针分开检查简单问数与复杂解读。单店基线解读必须走 store_brief，解析为 rule 且模型解析调用数为零。先返回数据预览，再由 Dify 完成解读。若退回规则解读，云端检查失败。独立的 S0145 Chatflow、外部 POS 与企业微信不在此范围内。
- 结果写入 eval/reports/stack-acceptance.json。退出码 0 表示上述验收通过，2 表示基础链路通过但缺少 Dify 配置，1 表示失败。stage 标记停止位置。若 cleanup 为 failed，仅核查报告中的随机项目名。
- /readyz 返回 204 表示可查询业务表且已配置的 Redis 可响应，503 表示依赖不可用。该接口不调用模型，不验证同步时效。

正式上线仍需目标环境的发布授权和配置，关闭 AUTO_SEED，接入真实业务数据，核对账号范围和回滚方案。下方默认演示配置会初始化模拟数据。

### 多轮复测

在项目根目录执行以下命令。默认仅跑一轮，传入 --rounds 3 将连续执行三次基线解读，每次新建会话，使用同一家店。配置 Dify 后会产生相应的云端调用费用。无需重新导入独立的 Chatflow 模板。

~~~powershell
.\.venv\Scripts\python.exe scripts\accept_stack.py --rounds 3
~~~

查看 checks.samples 逐次核对 preview_ms（经营数据）、first_text_ms（首段云端文字）与 ms（完整响应）。checks.manager 保留最后一轮结果。checks.performance 汇总达标轮数和实际出现增量文字的轮数。只有完整响应到达时，first_text_ms 为空。passed 表示功能验收结果，性能需另看首段数据 2 秒、完整回答 5 秒两个目标。

## Docker 演示

在单独解压的干净目录使用示例配置。需要 Docker Compose v2，8000、3306 和 6379 不能被占用。默认数据库口令仅用于演示，不得复用于实际环境。

~~~powershell
docker compose --env-file .env.example config --quiet
docker compose --env-file .env.example up -d --build
docker compose --env-file .env.example ps
Invoke-RestMethod http://127.0.0.1:8000/api/meta
~~~

首次建库需等待服务就绪。在[经营问数](http://127.0.0.1:8000/?mode=local#qa)提问，检查数据库和缓存容器状态。失败时查看 docker compose logs app。结束时用 `docker compose --env-file .env.example down`，保留数据库卷。Compose 默认开启模拟数据初始化。不要连接企业生产库。

## 其他环境

[Windows 启动与停止](development/PHASE20B.md) · [校验 ZIP](development/PHASE20C.md) · [模拟同步](../SYNC.md)。开发时可在独立环境安装 requirements.txt 后执行 python main.py，默认 8000，读取本地 .env，勿与容器同时占用端口。

## 电脑端故障恢复验收

2026-12-30，离线回归 179 项通过。Chrome 1366 × 768 使用临时数据库及登录店长账号，验证查询营业额、数据库异常返回 503、保留原问题供手动重发、恢复后金额一致、跨店查询返回 403。Dify 超时、503 和 429 使用模拟上游。未进行手机端验收。

在项目根目录执行以下 PowerShell 命令启动独立容器演练。需要 Docker Desktop 的 Linux 容器引擎和项目虚拟环境。

~~~powershell
.\.venv\Scripts\python.exe scripts\accept_stack.py --recovery
~~~

脚本使用随机 Compose 项目、临时库和生成的测试账号，不读取项目 .env，不调用云模型。退出时尝试清理本次项目和临时卷。结果写入 eval/reports/recovery.json，只有 passed 为 true 且 cleanup 为 done 才视为通过。2026-12-30 北京时间 09:55:21 启动的隔离演练 storeops-check-33e6d43b7117 已通过下表六步，MySQL、Redis 和 HTTP 联调通过，临时项目已清理。该次使用生成的测试数据和本地规则，未调用 Dify，未在生产服务器停启服务。

| 步骤 | 验收预期 |
| --- | --- |
| baseline | 店长查询金额与 MySQL 一致，拒绝跨店访问 |
| mysql_down | 停止临时 MySQL，问数和 /readyz 返回 503，不用缓存金额代替结果 |
| mysql_restored | 启动 MySQL，原登录和会话恢复问数，/readyz 返回 204 |
| redis_down | 停止临时 Redis，问数降级到内存，/readyz 返回 503 |
| redis_online | Redis 启动后应用继续使用内存，避免切回旧缓存，/readyz 仍返回 503 |
| app_restored | 重建临时应用容器，/readyz 返回 204，复核金额、权限及跨进程 Redis 会话 |

正式环境中，若 Redis 恢复后仍使用内存，先确认 Redis 可用并检查缓存时效，再按部署流程重启受影响的应用进程。内存中的临时对话可能丢失。数据库写入结果不明时先核对记录，避免重复提交。

电脑端浏览器复验可运行 node scripts/check_workspace.cjs --recovery，需要 Playwright、Chrome 和项目 Python 环境。

## 电脑端数据权限验收

正式使用时开启 AUTH_ENABLED。免登录演示中的角色切换仅用于展示。登录后服务端按账号分配范围，店长只看本店，区域负责人只看所辖区域。运行监控仅向已登录管理员开放。

- 账号调整通过 provision 的替换流程完成，使旧登录失效。新会话缓存按账号、角色、范围及会话编号区分。部署本次更新后旧上下文不会自动续接，需要重新说明门店和日期。数据库中的历史问答保留。
- 同账号调店后禁止对原范围的回答提交反馈。旧版问答记录缺少范围标记时，受限账号也无法对其提交新反馈。正常复盘历史与导出仍按授权范围查询。
- 认证模式的 API 响应使用 Cache-Control no-store，包含导出和异常响应。用户主动下载的文件仍会留在电脑上。登录校验失败只返回通用提示。配置对象打印和默认序列化不包含连接地址、密码、模型密钥和授权映射。
- 在项目根目录通过 python -m pytest tests/test_permissions.py tests/test_phase5.py 复验接口，通过 node scripts/check_workspace.cjs --permissions 复验 Chrome 1366 × 768 页面。脚本使用临时账号和生成数据。新增缓存用例使用内存及模拟 Redis，不能代替部署后的真实 Redis 联调。

## 电脑端运维与恢复

### 本地启动器

在项目根目录使用以下入口。重启只处理本项目当前受管的实例，未受管的旧服务和 Docker 服务不会被停止。

| 入口 | 行为 |
| --- | --- |
| StoreOps-Local.cmd | 启动 8020 本地演示，数据库为 data/phase20b/local.db |
| StoreOps-Status.cmd | 本地实例先查 /readyz，再查 /api/meta。云端使用原有巡检 |
| StoreOps-Stop.cmd | 请求当前会话正常退出 |
| StoreOps-Restart.cmd | 保持原模式。重启本地实例前做备份和恢复校验，云端模式先检查配置 |
| StoreOps-Backup.cmd | 为 8020 本地库创建新备份 |
| StoreOps-Verify.cmd | 将最新本地备份恢复到临时目录，比对完整性、外键和五张业务表行数 |
| StoreOps-RestoreCopy.cmd | 在 data/restored 下恢复到新文件，不改当前服务指向 |

更新后下次启动本地版时自动检查备份，每小时复查一次，距离最近一次有效备份满 24 小时再生成。失败会在启动窗口提示并于下一次复查重试。备份不覆盖其他演示库、WSL 云端数据、Redis 或 Dify 配置。

备份保存在 backups/storeops/local 和 backups/storeops/mysql 下，目录名采用 UTC 时间和随机编号。手动使用指定版本时执行以下命令。

~~~powershell
$python = '.\.venv\Scripts\python.exe'
& $python scripts/store_backup.py status
& $python scripts/store_backup.py verify --snapshot '替换为备份目录名'
& $python scripts/store_backup.py restore-copy --snapshot '替换为备份目录名'
~~~

本地备份采用 SQLite 在线备份接口，包含已提交的 WAL 数据。备份包含业务记录及账户信息，未加密，默认不自动删除。限制目录访问权限，定期转存到受控的独立介质并核对磁盘空间。SHA-256 用于检测文件变化，仅恢复可信来源的备份。手动切换前先停写并保留现库，旧库副本不得直接接入对外服务。

### Docker Compose 的 MySQL 与应用发布

下列命令针对已经运行的 docker-compose.yml。需具备 Docker 引擎访问权限，且本机已有 mysql:8.4。MySQL 导出在数据库容器内执行，使用单事务快照。恢复演练仅向无网络、无宿主机挂载的临时 MySQL 实例导入，检查表及行数。演练过程需要足够的内存容量。不要在备份期间修改表结构。

~~~powershell
$python = '.\.venv\Scripts\python.exe'
& $python scripts/store_release.py health
& $python scripts/store_backup.py backup --mysql
& $python scripts/store_backup.py verify --mysql
~~~

持续自动备份可在独立终端运行 `& $python scripts/store_backup.py watch --mysql`。关闭进程即停止自动检查。也可让已有调度器周期调用 `daily --mysql`。本次没有安装系统级定时任务。

需发布时执行 `& $python scripts/store_release.py deploy`。脚本为运行中的应用镜像添加保留标签，构建候选镜像，备份和验证 MySQL，再仅替换 app。若候选镜像未通过健康检查，自动尝试恢复旧镜像。手动回退执行 `& $python scripts/store_release.py rollback`。回滚记录存于 data/releases/rollback.json，依赖原宿主机的镜像和当前 Compose 配置。直接执行 compose up 可能切换回默认镜像。应用回滚不恢复配置和数据库，不适用于不兼容的表结构变更。

### 隔离演练

~~~powershell
.\.venv\Scripts\python.exe scripts/accept_maintenance.py
~~~

使用随机 Compose 项目和生成数据，在独立环境完成构建、MySQL 导出及恢复、应用切换、回滚、清理。结果写入 eval/reports/maintenance.json。验收时核对 passed、rollback 和 cleanup。2026-12-30 本地 SQLite 恢复已通过，核对 240 家店、20160 条日指标及 1680 条库存记录。96 项相关测试通过。Docker 配置已校验，实机演练仍待具有引擎访问权限的终端执行。
