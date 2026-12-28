# StoreOps Agent · 连锁餐饮门店经营智能体

「昨天营业额多少？那客流呢？明天怎么排班？」在同一个店长会话里查经营数据、核对异常、生成排班与备货建议。区域运营可以在授权范围内比较多家门店。

[快速体验](#快速体验) · [两分钟演示](docs/walkthrough.mp4) · [技术设计](docs/architecture.md) · [真实数据接入](docs/data-integration.md) · [质量报告](docs/evaluation.md) · [版本记录](CHANGELOG.md)

![在本地演示环境中切换店长、连续问数、查看排班与复盘并验证跨店拦截](docs/preview.gif)

## 快速体验

推荐 Windows 和 Python 3.13。解压源码包，在项目根目录打开 PowerShell。首次安装依赖需要联网，运行演示不需要模型密钥或独立数据库。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\StoreOps-Local.cmd
~~~

启动完成后打开 [本地经营问数](http://127.0.0.1:8020/?mode=local#qa)。切换到**店长**，使用页面显示的本店。用 `StoreOps-Status.cmd` 查看状态，`StoreOps-Stop.cmd` 停止本次启动。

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
| Windows 快速体验 | 上面的 8020 启动器 | SQLite、进程缓存和本地规则 |
| 容器演示 | [Compose 指南](docs/deployment.md) | Docker、MySQL、Redis，应用使用 8000 |
| 接入 Dify | [配置和验证](docs/dify.md) · [工作流全图](docs/dify.svg) | 匹配的模型插件、身份映射和网关 |
| 模拟 POS 与库存 | [同步教程](SYNC.md) | 两个模拟 HTTP 服务 |
| 企业试点 | [数据来源与字段约定](docs/data-integration.md) | 自有适配接口和独立应用库 |

切换到 MySQL 只改变存储位置。接入模式仍需复核示例制度和诊断阈值。默认演示不要开放到公网。

## 一次经营问数如何完成

~~~mermaid
flowchart TD
    A[浏览器与 ECharts] --> B[FastAPI]
    B --> C[本地规则与会话]
    B --> D[Dify Chatflow]
    D --> E[工具网关与身份核验]
    C --> F[经营指标与建议服务]
    E --> F
    F --> G[(SQLite 或 MySQL)]
    F --> H[进程缓存或 Redis]
~~~

后端负责指标计算和权限校验。云端模式按工作流组织工具调用。本地模式也能独立完成问数、知识检索和多轮追问。[查看一条请求的执行过程](docs/architecture.md)

![本地回答的阶段耗时和工具执行记录](docs/trace.png)

## 怎样验证结果

从页面左下角打开「离线评测报告」。可载入个人重跑的 JSON，对照回归用例和独立 SQL 结果。[评测口径与失败案例](docs/evaluation.md) · [复现步骤](CONTRIBUTING.md)

![固定测试集的八项离线检查](docs/quality.png)

<details>
<summary>更多界面与证据</summary>

![经营看板](docs/01_overview.png)
![跨门店请求拦截](docs/permission.png)
![排班建议](docs/08_schedule_result.png)
![经营复盘](docs/10_review_result.png)

</details>

## 开发导航

[后端](app/) · [浏览器界面](static/) · [工作流](dify/) · [评测集](eval/) · [测试](tests/) · [开发记录索引](docs/development/README.md) · [故障排查](docs/deployment.md) · [安全说明](SECURITY.md)

历史文档保留各阶段的本机联调证据。

## 商业使用

项目原创代码和配套文档采用 [MIT 许可证](LICENSE)，允许商业使用、修改和再分发。分发副本或实质部分时请保留版权及许可声明。查看[第三方组件清单](THIRD_PARTY_NOTICES.md)。许可不包含生产部署、数据授权或服务可用性保证。
