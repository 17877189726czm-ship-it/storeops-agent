# StoreOps Agent · 连锁餐饮门店经营智能体

[下载 v1.0.0](https://github.com/17877189726czm-ship-it/storeops-agent/releases/tag/v1.0.0) · [版本记录](CHANGELOG.md) · [下载校验与安装](PHASE20C.md)

请下载发行页的 `StoreOps-*.zip` 和同名 `.sha256` 文件。需要 Python 环境，首次使用建议选择离线演示。私有仓库仅向已授权的成员提供下载。

Windows 快速启动见 [20B 部署与安全停止](PHASE20B.md)。安装依赖后双击 `StoreOps-Local.cmd` 体验本地版。已配置 17C 的电脑可用 `StoreOps-Cloud.cmd`，会开启 ngrok 公网隧道。查看状态用 `StoreOps-Status.cmd`，结束本次启动用 `StoreOps-Stop.cmd`。

店长想知道午高峰该安排多少人，区域运营想找出营业额下滑的门店。这个项目用同一套经营指标支持两类用户，从查询数据、分析异常，到排班和复盘。

**本地演示**使用合成数据，无需模型密钥。首次启动生成 240 家模拟门店、84 天共 20,160 条日指标。截图为示例，实际日期随初始化时间变化。

已有固定演示快照的开发环境可运行 `python scripts/check_dify_15i.py --report` 复验第 15 阶段。环境要求及验收范围见 [15I 离线整体验收](PHASE15I.md)。

8016 的店长通知默认只在本机模拟。运行 `python scripts/check_wecom_16.py` 验证通知、定时任务与店长处理回写。详见 [第 16 阶段企微通知](PHASE16.md)。

经营复盘查询次数、固定快照结果一致性与本机并发测试见 [17A 复盘查询优化](PHASE17A.md)。

MySQL 与 Redis 连接池、隔离压测及验收范围见 [17B 数据层验收](PHASE17B.md)。

已有 15A 固定快照和 17B 本机环境时，使用 [17C Web 与只读网关联调](PHASE17C.md) 启动 8017 和 8018。

服务运行中可执行 `python scripts/check_phase17d.py`，查看 [17D 最终验收、脱敏备份与工作流检查](PHASE17D.md)。

运行 `python scripts/eval_phase18.py --baseline eval/phase18_baseline.json`，查看 [18 智能体质量、检索性能与云端用量验收](PHASE18.md)。

“使用效果”中可展开查看最近所选时段内最慢的五条回复，详见 [19A 慢回复排查](PHASE19A.md)。

云端问数的超时窗口、重试与会话恢复见 [19B 接口超时与异常恢复](PHASE19B.md)。

运行 `python scripts/monitor_phase19c.py --watch` 开启 [19C 本机服务监控与告警](PHASE19C.md)。独立运行，无需重启 8017。

保持 19C 监控运行，在另一终端执行 `python scripts/check_phase19d.py`，详见 [19D 系统稳定性综合验收](PHASE19D.md)。

[20A 代码审查与交付检查](PHASE20A.md) 记录了清理范围和复测方法。Docker Compose 演示端口 8000、3306、6379 默认仅绑定 127.0.0.1。

## 数据从哪里来？

仓库中的演示数据由程序生成，未接入任何餐饮品牌的线上系统。**切换到 MySQL 只改变存储位置，不会自动读取收银系统的订单。**

| 目的 | 运行方式 | 数据来源 |
| --- | --- | --- |
| 看经营看板 | 默认配置运行 `python main.py` | [种子脚本](app/seed.py) 生成模拟指标 |
| 体验同步与补数 | `python scripts/start_demo.py` | [本机模拟服务](mock_services/) 通过 HTTP 提供订单和库存 |
| 对接自己的系统 | 按[接入指南](docs/data-integration.md)配置后运行 `python main.py` | 由使用者提供获授权的 POS 和库存接口，写入独立应用库 |

接入模式仍会初始化示例诊断规则和知识文档。正式使用前请按门店实际制度核对，排班和备货建议也需要人工复核。

![经营概览](docs/01_overview.png)

## 快速启动

在项目根目录用 Python 3.11+ 创建虚拟环境。以下命令适用于 Windows PowerShell，已使用 Python 3.13 测试应用。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
~~~

打开 [经营首页](http://127.0.0.1:8000/) 或 [接口文档](http://127.0.0.1:8000/docs)。首次加载需要等待建表和生成数据。按 Ctrl+C 停止。

默认使用 SQLite 和进程内缓存。需要接入 MySQL、Redis 或大模型时，参考 [.env.example](.env.example) 在本地新建 .env。应用启动时会建表，请使用独立空库，勿直接连接 POS 生产库。默认演示关闭登录，仅限本机使用。

## 体验一次门店复盘

用同一个虚拟环境运行 `python scripts/start_phase5.py`，使用终端生成的账号进入[登录演示](http://127.0.0.1:8015/?mode=local#overview)。以下步骤可按页面分别操作。

| 场景 | 试一试 | 核对重点 |
| --- | --- | --- |
| 区域问数 | 昨天哪家店营业额降幅最大？ | 对比日期、门店范围、降幅 |
| 继续追问 | 那这家店的客流呢？ | 门店和日期是否沿用 |
| 异常诊断 | 查看该店客流、客单价变化 | 将指标变化与待核实的原因分开 |
| 排班与备货 | 查看高峰时段和库存建议 | 由店长结合实际人手和到货情况确认 |
| 经营复盘 | 生成经营总结 | 对照原始指标核实结论 |

![多轮问数](docs/03_qa_followup.png)

<details>
<summary>查看排班建议与经营复盘</summary>

![排班结果](docs/08_schedule_result.png)
![经营复盘](docs/10_review_result.png)

</details>

## 系统架构

~~~mermaid
flowchart TD
    A[浏览器与 ECharts] --> B[FastAPI 应用]
    B --> C[本地解析与对话状态]
    D[Dify Chatflow] --> E[独立工具网关]
    E --> F[身份映射与范围校验]
    C --> G[经营指标与业务服务]
    F --> G
    G --> H[(SQLite 或 MySQL)]
    G --> I[进程缓存或 Redis]
~~~

经营查询使用预定义业务接口。检查问题时，可以从 [意图解析](app/services/nlu.py)、[对话状态](app/services/dialogue.py) 追到 [指标计算](app/services/metrics.py) 和 [诊断规则](app/services/diagnosis.py)。外部模型和 Dify 需要单独配置。

## Dify 工作流

[下载 DSL](dify/store_agent.yml) · [接入和验收说明](docs/dify.md)

导出文件包含 96 个节点、95 条边，服务地址和令牌留空。节点代码保存在 [dify](dify/) 中。云端导入与真实模型调用仍需在目标环境验证。

## 测试与错误分析

在已安装依赖的环境执行 `python -m pytest`。本次 Windows 隔离副本运行通过 411 项测试。测试使用临时 SQLite，关闭真实外部调用。这个数字衡量回归用例通过情况，不能用作模型准确率。

| 回归场景 | 可能出错的地方 | 验证方式 |
| --- | --- | --- |
| 单店查询后追问客流 | 丢失门店范围，误用区域汇总 | 对照返回的门店 ID、单店标记和日期 |
| 同区域两个店长互查 | 只校验区域，泄露其他门店数据 | 分别测试本人、其他门店和未知用户 |
| 知识查询超时 | 将服务失败解释为没有制度 | 模拟超时和空结果，检查返回状态 |

参见 [网关回归用例](tests/test_dify_14e.py)、[标准问答集](eval/golden_qa.jsonl) 和 [评测脚本](scripts/eval_qa.py)。

## 更多资料

[开发记录](docs/development.md) · [账号权限](PHASE5.md) · [多轮对话](PHASE6.md) · [数据同步](SYNC.md)

本仓库用于业务模拟与技术演示。未包含真实门店经营数据或可直接使用的服务凭据。生产部署前需独立验证身份认证、数据来源、外部服务及访问范围。
