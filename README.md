# StoreOps Agent

![连锁餐饮门店经营智能体，杭州人民广场店演示数据与同星期基线对比](docs/storeops.svg)

[桌面演示](#桌面演示) · [快速运行](#快速运行) · [技术设计](#技术设计) · [回答质量](docs/answer-quality.md) · [工作流全图](docs/dify.svg) · [部署指南](docs/deployment.md)

## 桌面演示

**“昨天哪家店营业额下降最多？”** 区域运营选中华东区，系统在 4 家店中找到 2 家符合筛选条件的门店，按降幅返回第一名。接着问“为什么下降？”，就能沿用刚才的门店和日期。

![区域运营查看门店实收排名、降幅和查询范围](docs/desktop-ranking.png)

**怎么核对这个回答？** 杭州人民广场店 12 月 29 日实收 5,551.21 元。过去四周同星期平均实收 7,648.79 元，按 `(5551.21 ÷ 7648.79 − 1) × 100%` 计算，降幅约为 **27.4%**。同期客流下降 25.0%，客单价下降 0.7%。店长可以先查客流变化最大的时段，再核对当天的活动和人员安排。仅凭这些数字无法确定原因。

| 店长看本店 | 区域运营追问异常 |
| --- | --- |
| [![店长工作台](docs/desktop-manager.png)](docs/desktop-manager.png) | [![异常门店诊断](docs/desktop-diagnosis.png)](docs/desktop-diagnosis.png) |
| 核对营业额、库存更新时间和缺货风险 | 拆分客流、转化率和客单价的变化 |

> 三张截图来自[电脑端自动化演示](scripts/desktop_journey.cjs)，使用模拟数据。店长和区域运营的查询范围不同。演示截图与本机快速启动使用不同数据集，日期和金额会有差异。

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
