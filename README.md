# StoreOps Agent · 连锁餐饮门店经营智能体

**区域运营用一句话找出降幅最大的门店，店长接着查客流、看库存、安排明天的班次。**

![门店实收与过去四周同星期均值对比，使用模拟数据](docs/storeops.svg)

[业务场景](#解决了什么问题) · [桌面演示](#桌面演示) · [测试结果](#哪些测试通过了) · [快速运行](#快速运行) · [技术设计](#技术设计) · [工作流全图](docs/dify.svg)

## 解决了什么问题

| 谁遇到了什么麻烦 | 在工作台里怎么做 | 能据此做什么决定 |
| --- | --- | --- |
| 区域运营逐店对报表，容易把“卖得最少”和“下滑最重”混在一起 | 分开计算实收排名和降幅排名，展示比较基准，支持追问“为什么下降？” | 确定先联系哪家店，以及优先核查哪项指标 |
| 店长在收银和库存系统间来回切换，两边的数据可能更新于不同时间 | 分别显示销售和库存更新时间，沿用当前门店查询结存、缺货与积压风险 | 看清库存快照有多新，再决定是否需要盘点或补货 |
| 查完昨天的异常，还要重新选店、查库存、做排班和复盘 | 在同一会话里继续问“这家店库存怎么样”“明天怎么排班”，复盘时保留原营业日 | 核对高峰时段和建议人数，再由店长确认安排 |

> **如果模型把营业额写错了呢？** 测试中，我们把虚构的 `987654.32 元` 拆成两段返回。普通回答和流式回答都没有把错数发给用户，系统改用后端已核对的金额生成回答，问答日志里也没保存错数。[查看故障注入用例](tests/test_resilience.py)

## 桌面演示

**“昨天哪家店营业额下降最多？”** 区域运营选中华东区，系统在 4 家店中找到 2 家符合筛选条件的门店，按降幅返回第一名。接着问“为什么下降？”，就能沿用刚才的门店和日期。

![区域运营查看门店实收排名、降幅和查询范围](docs/desktop-ranking.png)

**怎么核对这个回答？** 杭州人民广场店 12 月 29 日实收 5,551.21 元。过去四周同星期平均实收 7,648.79 元，按 `(5551.21 ÷ 7648.79 − 1) × 100%` 计算，降幅约为 **27.4%**。同期客流下降 25.0%，客单价下降 0.7%。店长可以先查客流变化最大的时段，再核对当天的活动和人员安排。仅凭这些数字无法确定原因。

| 店长看本店 | 区域运营追问异常 |
| --- | --- |
| [![店长工作台](docs/desktop-manager.png)](docs/desktop-manager.png) | [![异常门店诊断](docs/desktop-diagnosis.png)](docs/desktop-diagnosis.png) |
| 核对营业额、库存更新时间和缺货风险 | 拆分客流、转化率和客单价的变化 |

> 三张截图来自[电脑端自动化演示](scripts/desktop_journey.cjs)，使用模拟数据。店长和区域运营的查询范围不同。演示截图与本机快速启动使用不同数据集，日期和金额会有差异。

## 哪些测试通过了

**一次修复过程**　最初 48 个问答接口用例只通过 22 个。例如，问“昨天赚了多少钱”会得到营业额，问完前天营业额再追问“客流呢”会跳回最近一天。修复后，缺少成本费用时会说明无法计算利润，追问时则沿用前天。原用例复测 **48/48**，再加入两条区域排名用例，最终 **50/50**。[初测与复测明细](docs/answer-quality.md)

### 本次专项回归

| 测试项目 | 通过数 | 具体核对了什么 |
| --- | ---: | --- |
| [问答质量](tests/test_answer_acceptance.py) | 50/50 | 口语和错字、利润与营业额区分、连续追问、缺数、跨店拒绝和工具超时 |
| [异常与降级](tests/test_resilience.py) | 30/30 | 模型错数、超时、限流、数据库及 Redis 故障时的响应与日志 |
| [门店排名](tests/test_business_rank.py) | 11/11 | 优化前后结果一致，并列第一不误报唯一第一，无匹配门店时保留筛选条件 |
| [权限与隔离](tests/test_permissions.py) | 6/6 | 角色可见范围、不同账号的会话隔离、凭据与报表隐私 |
| [连续业务操作](tests/test_desktop_journey.py) | 6/6 | 从排名追问到库存、排班和复盘，核对门店、日期、库存量和区域合计 |
| [数据更新时间](tests/test_live_times.py) | 2/2 | 分别核对销售与库存时间，旧库存缺时间时保持未知 |

上述 **105 项后端用例**全部通过，另有 **22 项前端测试**和[店长、区域运营两条浏览器流程](scripts/desktop_journey.cjs)通过。使用模拟数据和受控故障，50 条问答已计入 105 条，同一问题可能覆盖两个接口。结果仅代表这些场景。

### 响应速度怎么测

[本机压力测试](docs/business-performance.md)使用 SQLite 和内存缓存，12 个工作线程在 120.2 秒内完成 19,392 次混合请求，其中 2,424 次跨店请求按预期被拒绝。店长查询昨日营业额的 P95 为 **120 毫秒**，区域查询最低营业额门店为 **373 毫秒**。P95 表示约 95% 的请求在该时间内完成。

[独立环境联调](docs/deployment.md)中，店长问营业额时，解析和回答都经过 Dify，单次端到端耗时 **12.315 秒**。本机压测数据不能代表云端模型速度。尚未测量真实门店节省的工时或经营收益。

<details>
<summary>复跑这 105 项后端用例和 22 项前端测试</summary>

按下方快速运行步骤安装 Python 依赖。前端测试另需 Node.js。在仓库根目录打开 PowerShell。

```powershell
$cases = @(
  'tests/test_answer_acceptance.py'
  'tests/test_resilience.py'
  'tests/test_business_rank.py'
  'tests/test_permissions.py'
  'tests/test_desktop_journey.py'
  'tests/test_live_times.py'
)
.\.venv\Scripts\python.exe -m pytest -o addopts= -q @cases
node --test (Get-ChildItem tests/qa_*.test.cjs).FullName
```

</details>

## 快速运行

Windows + Python 3.13。在 PowerShell 中执行以下命令。首次安装依赖需要联网，本地问数使用 SQLite 和规则解析，无需模型密钥。

```powershell
git clone https://github.com/17877189726czm-ship-it/storeops-agent.git
Set-Location storeops-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\StoreOps-Local.cmd
```

打开[本地经营问数](http://127.0.0.1:8020/?mode=local#qa)，选择区域运营，在同一会话中依次提问。

| 输入 | 观察结果 |
| --- | --- |
| 昨天哪家店营业额下降最多？ | 核对区域范围、排名和比较基准 |
| 为什么下降？ | 检查门店和日期是否沿用上轮结果 |
| 这家店的库存情况怎么样？ | 查看积压或缺货食材，核对库存时间 |
| 明天应该怎么安排人员？ | 对照高峰时段和建议在岗人数 |
| 帮我生成整个区域的经营复盘 | 检查范围是否从单店切回区域 |

运行 `.\StoreOps-Status.cmd` 查看状态，运行 `.\StoreOps-Stop.cmd` 停止。要观察订单和库存变化，可另行运行[模拟同步](SYNC.md)。销售和库存默认分别每 5 分钟和 15 分钟同步，实际更新时间取决于上游数据和同步结果。

<details>
<summary>店长演示与运行方式</summary>

[两分钟演示](docs/walkthrough.mp4) · [连续问数动图](docs/preview.gif) · [跨店权限检查](docs/permission.png)

切换到店长角色，在同一个会话中试试以下问题。

| 试着输入 | 观察什么 |
| --- | --- |
| 昨天本店营业额是多少 | 核对门店、营业日和金额，展开执行记录 |
| 那客流呢 | 检查门店和日期是否延续 |
| 本店明天排班和备货 | 核对时段与库存建议，需店长确认 |
| 查询其他门店的营业额 | 输入明确的其他门店编号，检查权限拦截 |

演示库由[种子脚本](app/seed.py)生成 240 家模拟门店 × 84 天，共 20,160 条日指标。演示日期以本机初始化时间为准。长期未更新时请用页面上的具体日期。未使用真实品牌的经营数据，企业微信通知仅作模拟。无登录的角色切换仅供本机展示。

## 选择运行方式

| 用途 | 入口 | 前提 |
| --- | --- | --- |
| Windows 快速体验 | 本地 8020 启动器 | SQLite、进程缓存和本地规则 |
| 容器演示 | [Compose 指南](docs/deployment.md) | Docker、MySQL、Redis，应用使用 8000 |
| 接入 Dify | [配置和验证](docs/dify.md) · [工作流全图](docs/dify.svg) | 匹配的模型插件、身份映射和网关 |
| 模拟 POS 与库存 | [同步教程](SYNC.md) | 两个模拟 HTTP 服务 |
| 企业试点 | [数据来源与字段约定](docs/data-integration.md) | 自有适配接口和独立应用库 |

切换到 MySQL 只改变存储位置。接入模式仍需复核示例制度和诊断阈值。默认演示不要开放到公网。

</details>

## 技术设计

```mermaid
flowchart LR
  UI["店长 / 区域运营"] --> API["FastAPI · 身份与范围校验"]
  API --> R["本地规则"]
  API --> D["可选 Dify 工作流"]
  R --> S["经营查询与计算"]
  D --> G["工具网关与身份核验"] --> S
  S --> DB[("SQLite / MySQL")]
  S --> C["进程缓存 / Redis"]
  S --> V["回答与 ECharts 图表"]
```

- **数据从哪里来？** [数据接入](docs/data-integration.md)介绍 POS 销售、库存快照和增量同步。[架构说明](docs/architecture.md)介绍权限、查询和缓存。
- **模型负责什么？** 本地模式可独立使用。接入 Dify 时，按[配置指南](docs/dify.md)导入[工作流模板](dify/store_agent.yml)，配置自己的服务地址和令牌。经营数字由后端计算。
- **怎么验证？** [回答质量](docs/answer-quality.md)记录问题与修复，[评测说明](docs/evaluation.md)列出样本范围、对账和故障测试，[并发测试](docs/business-performance.md)区分业务场景与耗时。样本结果仅适用于对应测试条件。

```powershell
.\.venv\Scripts\python.exe scripts/check_distribution.py
.\.venv\Scripts\python.exe -m pytest tests/test_delivery.py tests/test_desktop_journey.py
```

## 开发与维护

| 目录 | 内容 |
| --- | --- |
| [app](app) · [static](static) | 后端接口、业务计算与桌面工作台 |
| [dify](dify) · [mock_services](mock_services) | 工作流、经营知识、模拟 POS 与库存服务 |
| [eval](eval) · [tests](tests) · [scripts](scripts) | 评测样本、回归测试、启动和维护工具 |

本地演示仅供本机体验。接入业务数据前请阅读[部署指南](docs/deployment.md)和[安全说明](SECURITY.md)，配置认证并验证角色权限。

[参与贡献](CONTRIBUTING.md) · [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)

<details>
<summary>评测证据与历史版本</summary>

[执行记录](docs/trace.png) · [离线评测](docs/quality.png) · [经营看板](docs/01_overview.png) · [排班建议](docs/08_schedule_result.png) · [经营复盘](docs/10_review_result.png) · [开发记录](docs/development/README.md) · [版本记录](CHANGELOG.md)

</details>

## 商业使用

项目原创代码和配套文档采用 [MIT 许可证](LICENSE)，允许商业使用、修改和再分发。分发副本或实质部分时请保留版权及许可声明。查看[第三方组件清单](THIRD_PARTY_NOTICES.md)。许可不包含生产部署、数据授权或服务可用性保证。
