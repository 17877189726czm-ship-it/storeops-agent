# 门店经营智能体 · 连锁餐饮 Demo

面向连锁餐饮集团的「门店经营智能体」演示项目：把 **问数 → 诊断 → 排班 → 复盘** 串成一条可追溯的闭环，
统一指标口径、同星期基线、角色数据权限与推送留痕。技术栈对应项目经历：**通义千问 / Dify + FastAPI + MySQL + Redis + ECharts + 企业微信 + Docker**（未配置外部服务时自动降级，开箱即跑）。

## 第六阶段 · 经营问数与多轮对话

沿用第五阶段启动器，进入[本地问数](http://127.0.0.1:8015/?mode=local#qa)，按[第六阶段演示与验收](development/PHASE6.md)验证歧义澄清、区域排名追问和跨日期排班。

## 第五阶段 · 账号权限与多门店并发

运行 `python scripts/start_phase5.py`，用终端生成的账号密码打开[本机登录页](http://127.0.0.1:8015/?mode=local#overview)。独立演示启用认证，主服务默认沿用旧配置。账号管理、权限边界和并发结果见[第五阶段验收](development/PHASE5.md)。

## 第四阶段 · 智能体与离线评测

运行 `python scripts/start_local_workflow.py --today` 并打开 [本地工作流](http://127.0.0.1:8012/?mode=local#qa)。带此参数时按启动当天日期使用独立演示库，同日重启继续使用同一个库。原有数据库不变。新增依赖 NumPy，完整说明见 [第四阶段验收](development/PHASE4.md)。

## 第三阶段 · 本地工作流

在项目根目录运行 `python scripts/start_local_workflow.py`，打开[本地经营问数](http://127.0.0.1:8012/?mode=local#qa)。也可以在已有问数页面切换到「本地工作流」。切换模式或门店范围会开启新对话。

这个独立启动器只监听本机，使用 `data/local_workflow.db`，首次生成 240 家门店、84 天的模拟数据。后续复用已有库，日期不会自动前移。启动器关闭外部模型、推送、定时任务、业务数据同步和外部工具密钥。已有主服务的配置不变。演示角色由请求提供，缺少生产级身份认证，运行记录含原始问题，请勿直接公开主服务。

在区域运营视角试用以下问法。

1. “昨天营业额最低的店是哪家，为什么？给出明天排班备货建议，再生成复盘”。展开执行记录，核对各业务步骤的门店编号。建议和复盘仅供预览，不自动推送或写入正式报告。
2. 接着问“这家店库存如何”，检查是否沿用同一家店。切换范围或新建对话后上下文清空。
3. “对比上周与上上周的营业额和客单价”。上周指数据截止日所在周之前的完整自然周。周期对比要求两期所有门店每天均有数据。客单价按总营业额除以总订单量计算。
4. “巡店标准是什么”，核对知识来源。运行 `python scripts/export_workflow_knowledge.py` 可重新生成 [9 篇内置知识文档](../dify/knowledge)，会覆盖同名导出文件。

本地入口为 `POST /api/workflows/run?local_only=true`，请求体与常规问数相同。最近 50 条记录见 `GET /api/workflows/runs`，累计统计见 `GET /api/workflows/stats`。完成率按已记录的工作流计算，权限拒绝等未落库请求不进入分母。好评率只计已评价记录。工具接口 `POST /api/tools/metrics/compare` 需要工具凭据及服务端范围，使用 `start_date` 和 `date` 指定本期，自动取紧邻的等长上期。未接入云端画布。

运行 `python -m pytest -p no:cacheprovider` 做全量验证，测试使用独立临时 SQLite 库。

## 第二阶段 · 数据接入演示

在 PyCharm 运行 [scripts/start_demo.py](../scripts/start_demo.py)，或在项目根目录执行 `python scripts/start_demo.py`。访问控制台给出的 `/#sync` 页面。默认主服务端口 8000，若被占用则使用 8010。POS 和库存使用 8001、8002。详见[接入说明与验收步骤](../SYNC.md)。

## 1. 功能与职责对应

| 模块 | 页面 | 能力 | 对应职责 |
| --- | --- | --- | --- |
| 经营总览 | 经营总览 | 核心 KPI（营业额/订单量/客流/客单价/翻台率/损耗率）及同星期基线变化、近 30 天趋势、区域/城市/店型/分星期拆解、异常门店 TOP、智能体运行指标（问数命中率、诊断采纳率、推送数）、「自动化任务」卡片（定时计划、下次执行时间、近 3 次运行记录、立即执行） | 01 设计 |
| 经营问数 | 经营问数 | 自然语言问数与多轮追问（排名、对比、趋势、概况、归因、排班、口径检索），输出结构化解析 JSON、ECharts 图表、数据表、口径脚注与追问建议；赞/踩反馈沉淀用于迭代 | 02 问数 |
| 异常诊断 | 异常诊断 | 6 类异常规则（客流下滑、客单下滑、量价齐跌、折扣依赖、转化下滑、损耗异常）+ 条件 JSON 热更新 + 严重度自动升级 + 命中证据链（当日值 / 基线 / 变化）+ 采纳/忽略/企微推送 | 03 诊断 |
| 排班备货 | 排班备货 | 预测次日营业额/客流/订单 → 分时需求 → 早班/晚班/高峰支援人数与缺口 → 鲜牛肉等 7 类短保食材采购与风险 → 一键推送企业微信（或模拟留痕） | 04 排班 |
| 经营复盘 | 经营复盘 | 集团/区域/门店 × 日报/周报，汇总经营指标、异常诊断、排班执行、红黑榜与行动建议，Markdown 可复制/打印，报告沉淀可追溯 | 06 迭代 |
| 知识库 | 知识库 | 9 篇口径与运营文档（指标口径 V2.3、基线口径、诊断 SOP、巡店标准、折扣规范、排班/备货指引、复盘方法论、权限说明），BM25 检索 + 片段高亮 | 02/06 |
| 角色与权限 | 顶栏 | 区域运营（按区域）/ 店长（仅本店），服务端强制收窄数据范围并返回范围提示 | 05 接口 |

## 2. 快速开始

**环境要求**：Python 3.11+（本机使用 `D:\Miniconda3\python.exe`，3.13 已验证）。

```bash
# 1) 安装依赖
pip install -r requirements.txt

# 2) 复制配置（全部留空也能运行）
cp .env.example .env

# 3) 启动（或直接在 PyCharm 里右键 Run main.py）
python main.py
# 打开 http://127.0.0.1:8000 ，API 文档 http://127.0.0.1:8000/docs
```

首次启动会自动建表并生成演示数据（固定随机种子，约 1–2 秒）：240 家门店 × 84 天 = 20160 条日指标、6 区域 × 4 城市 × 10 店、4 种店型，并注入 6 类异常门店；同时补齐最近 7 天诊断记录。数据落在 `data/store_ops.db`（SQLite）或你的 MySQL。

**不配置任何 Key 时的默认行为**

| 能力 | 默认（无外部服务） | 配置后 |
| --- | --- | --- |
| 问数 / 解读 / 排班说明 / 复盘 | 规则解析 + 确定性模板 | Dify 工作流优先 → 通义千问 → 规则兜底（自动降级） |
| 数据库 | SQLite `data/store_ops.db` | 填 `MYSQL_USER` + `MYSQL_PASSWORD` 自动切 MySQL 8.4 |
| 缓存 | 进程内 TTL 缓存（120s） | 填 `REDIS_URL` 自动切 Redis |
| 企业微信 | 模拟推送并写 `wecom_messages` 留痕 | 填 `WECOM_WEBHOOK_URL` 真实发送群机器人 markdown |
| 定时任务 | 进程内 APScheduler（默认关闭，可手动触发） | 填 `SCHEDULER_ENABLED=true` 每日自动诊断 + 集团日报复盘 |

## 3. 切换真实外部服务

修改 `.env` 后重启服务，运行 `python scripts/check_integrations.py` 自检。

```dotenv
# ---- MySQL 8.4（需先创建库：CREATE DATABASE store_ops_demo DEFAULT CHARSET utf8mb4;）----
DB_BACKEND=auto            # auto：填了账号密码即走 MySQL；也可显式 mysql / sqlite
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=你的密码
MYSQL_DB=store_ops_demo

# ---- Redis ----
REDIS_URL=redis://127.0.0.1:6379/0

# ---- Dify 工作流（搭建步骤见 dify/README.md）----
DIFY_BASE_URL=http://你的-dify-地址
DIFY_API_KEY=app-xxxxxxxx
DIFY_APP_TYPE=auto         # auto / workflow / chat

# ---- 通义千问（OpenAI 兼容模式，Dify 未配置或失败时的第二级）----
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 写到 /v1；代理/私有网关改成对应地址
DASHSCOPE_API_KEY=sk-xxxx
QWEN_MODEL=qwen-plus

# ---- 企业微信群机器人 ----
WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxx

# ---- 定时任务（APScheduler，每日自动诊断 + 集团日报复盘）----
SCHEDULER_ENABLED=true      # false = 仅保留手动触发接口 POST /api/scheduler/run
SCHEDULER_HOUR=7
SCHEDULER_MINUTE=30
SCHEDULER_TIMEZONE=Asia/Shanghai
SCHEDULER_USE_LLM=true      # 定时复盘是否调大模型生成「智能解读」；false 则只用规则模板（更快更稳）
```

切换 MySQL 后首次启动会自动建表并灌入演示数据（幂等：已有数据则跳过）。也可用 Docker 一键拉起 app + MySQL + Redis：

```bash
docker compose up -d --build     # 打开 http://127.0.0.1:8000
```

## 4. 演示路径（建议按闭环顺序体验）

1. **总览**：查看数据截至日、6 个 KPI 与同星期基线对比，切到「店长」视角看范围收窄；下方「自动化任务」卡片可见每日 07:30 的计划与下次执行时间，点「立即执行」手动跑一轮诊断 + 集团复盘（运行结果写入 `scheduler_runs` 留痕）。
2. **问数**（区域运营视角）依次提问：
   - `昨天营业额下降超过20%的门店有哪些` → 排名 + 图表 + 结构化 JSON + 命中诊断
   - `那华北区呢` → 多轮上下文继承（只换区域）
   - `上周客流趋势怎么样` → 新话题不继承上轮条件
   - `各区域客单价对比`、`石家庄大学城店昨天为什么下滑`、`损耗率怎么计算`
   - 对回答点 👍/👎，底部运行指标中的问数统计随之变化
3. **诊断**：查看异常门店、主因分布、7 日趋势；打开某条详情看证据链 →「采纳建议」或「推送企业微信」；展开「诊断规则」修改阈值，保存后重新扫描；点「导出 CSV」按当前日期、范围与筛选条件导出诊断记录（UTF-8 BOM + CRLF，Excel 可直接打开）。
4. **排班备货**：选门店（默认济南人民广场店）与目标日期（默认数据截止日次日，可选元旦看节假日系数），生成建议 → 查看分时曲线、班次表、备货风险 → 点「导出 CSV」导出概览 / 班次表 / 备货表三段 → 推送企微 → 在历史列表中回看。
5. **复盘**：选择范围（集团/区域/门店）与周期（日报/周报）→ 生成报告 → 「下载 Markdown」/ 复制 Markdown / 打印导出 PDF → 右侧历史复盘可回看。
   问数回答卡片底部也可「导出 Markdown / CSV」，与页面表格内容一致。
6. **知识库**：搜索「损耗率」「折扣审批」「翻台率」「巡店标准」查看口径来源。
7. **店长视角**：切到「店长」，范围自动变为单店；再问 `华北区营业额最高的是哪几家`，会看到"仅可查看本门店数据"的范围提示且结果只含本店。

## 5. 核心口径与算法

- **统一口径**（`app/services/metrics.py`）：营业额 = POS 实收；客单价 = 营业额 ÷ 订单量；翻台率 = 订单量 ÷ 桌数；转化率 = 订单量 ÷ 客流；损耗率 = 报损金额 ÷ 营业额。变化率除损耗率用百分点（pp）外均为百分比。
- **同星期基线**：目标日前 4 个同星期几的日均值（单日查询与诊断）；多日趋势对比紧邻等长上一周期。
- **诊断规则引擎**（`app/services/diagnosis.py`）：条件 JSON `{"all": [{metric, op, value}]}`，支持 `< <= > >= between`；营业额跌幅 ≤ -30% 或损耗率 ≥ 10% 自动升级为「高」；命名主因 + 建议 + 证据链。6 条默认规则：`R_TRAFFIC_DROP / R_TICKET_DROP / R_VOLUME_PRICE_DROP / R_PROMO_DEPENDENCE / R_CONVERSION_DROP / R_WASTE_SPIKE`。
- **排班与备货**（`app/services/scheduling.py`）：近 28 天同星期客流均值 × 近 7 日趋势系数（0.85–1.15）× 节假日系数 → 按店型分时占比拆到 12 个时段 → 每人每小时 8.5 单折算需求人数 → 早班 10–15 / 晚班 15–22 / 高峰支援 11–14、17–20 三班次（half-up 拆分并由富余班次调剂）→ 备货 = 预测消耗 × 目标覆盖天数，可用 < 0.8 天为缺货风险、超过保质期为积压风险。
- **问数解析**（`app/services/nlu.py` + `app/services/qa.py`）：规则解析兜底 + LLM JSON Schema 结构化解析；`is_followup_query` 判定是否继承上轮（前缀"那/再看/只看…"或极短追问），过滤条件覆盖时同步清理冲突维度；7 种意图 `metric_rank / metric_compare / metric_trend / metric_query / diagnose / schedule / knowledge`。
- **角色范围**（`qa.py::_effective_stores`）：店长固定单店、区域运营固定本区域；若问题条件越出范围，服务端收窄并在回答顶部给出提示。
- **大模型边界**（`app/services/qa.py` / `scheduling.py` / `review.py`）：模型只负责「解析」与「表达」——问数意图解析、问数解读、排班说明（≤260 字）、复盘「智能解读」（2–3 条要点、≤160 字）；指标数字、图表、表格、报告正文与口径始终由确定性代码生成。模型输出不合规（如复述 JSON、改写口径词）会被清洗或回退到规则模板，并在 `model_mode` 字段标明来源。
- **缓存**（`app/cache.py`）：Redis 可用时走 Redis，否则进程内 TTL；按前缀失效 `overview:` / `diag:` / `qa:`。
- **定时任务**（`app/services/scheduler.py`）：APScheduler `BackgroundScheduler` + `CronTrigger`（默认 `Asia/Shanghai` 每日 07:30，`SCHEDULER_ENABLED` 默认 false）。两个 Job：`daily_diagnosis` 扫描数据截止日全部门店并写入/覆盖诊断记录；`daily_review` 生成集团日报复盘并落库，非手动触发时当日已存在则跳过（幂等），手动触发会重新生成。每次运行写 `scheduler_runs`（job、trigger `scheduled|manual|startup`、status、耗时、detail、错误），异常被捕获落库为 `failed` 不影响调度器；接口可查状态 / 运行记录 / 手动触发（可指定 jobs 与业务日期）。
- **导出**（`app/services/export.py`）：CSV 统一 UTF-8 BOM + CRLF + 表格单元格转义，Markdown 表格转义 `|`；附件头同时给 ASCII `filename` 与 `filename*=UTF-8''…`，前端 `downloadFile()` 解析后触发浏览器下载。覆盖：诊断记录 CSV、排班建议 CSV（概览/班次/备货）、复盘报告 Markdown、问数结果 Markdown/CSV。
- **Golden 评测**（`eval/golden_qa.jsonl`，46 条）：覆盖排名/阈值、过滤、组合条件、分组对比、趋势、概况、诊断、排班备货、知识库口径九类问法；期望日期用相对规则（`days:[s,e]` / `last_week` / `this_month`）随数据截止日重算。`app/services/evaluation.py` 字段级对比 `intent / metrics / dimension / date_range / filters / condition / sort / rank_by / limit`（条件 `op` 做语义容差：`<=` 与 `<` 视为不同，浮点容差 1e-6），输出总体/核心字段准确率、逐字段准确率与失败明细。`scripts/eval_qa.py --mode rule` 测本地规则解析（当前 100%），`--mode llm` 测真实 Dify / 通义千问解析链路（报告写入 `eval/reports/` 并覆盖 `eval/latest_{mode}.json`，`--min-accuracy` 可用于 CI 门禁）。

## 6. 目录结构

```
门店智能体demo/
├─ main.py                    # 启动入口（uvicorn）
├─ app/
│  ├─ config.py database.py models.py schemas.py defaults.py
│  ├─ seed.py                 # 确定性演示数据（种子 42，异常注入）
│  ├─ knowledge_data.py       # 9 篇知识文档
│  ├─ cache.py                # Redis / 内存缓存
│  ├─ api/                    # system overview qa diagnosis schedule review knowledge scheduler
│  └─ services/               # metrics nlu qa diagnosis scheduling review knowledge llm wecom cache scheduler export evaluation
├─ static/                    # 前端单页应用（原生 JS + ECharts 本地副本）
├─ dify/README.md             # Dify 工作流搭建与调用契约
├─ eval/
│  ├─ golden_qa.jsonl         # Golden 问数评测集（46 条）
│  ├─ latest_{rule,llm}.json  # 最近一次评测结果
│  └─ reports/                # 历次评测报告（带时间戳）
├─ scripts/
│  ├─ check_integrations.py   # 外部服务连通性自检
│  └─ eval_qa.py              # Golden 评测脚本（rule / llm）
├─ tests/                     # pytest：口径/解析/诊断/排班/问数/复盘/定时任务/导出/评测/API
├─ Dockerfile docker-compose.yml requirements.txt
└─ .env.example
```

## 7. 测试

```bash
# 单元 / 接口测试（独立临时 SQLite，不会触碰开发库）
python -m pytest tests -q

# Golden 问数评测：规则解析（快） / 真实大模型解析（Dify 优先）
python scripts/eval_qa.py --mode rule
python scripts/eval_qa.py --mode llm --verbose
```

测试使用独立临时 SQLite 库（24 店 × 42 天）与 TestClient，强制关闭定时调度；覆盖指标口径、同星期基线、NLU 解析与多轮继承、规则校验与热更新、排班/节假日/推送、问数各意图与权限收窄、复盘生成、定时任务状态/手动执行/幂等/失败留痕、四类导出（CSV/MD/BOM/附件头）、Golden 评测引擎（日期相对化、字段对比容差、规则模式 100%）以及全部前端接口冒烟。

## 8. 主要 API（Swagger 见 /docs）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` `/api/meta` | 健康检查、元数据（数据截止日、区域/店型、集成状态、角色范围） |
| GET | `/api/overview?region=&store_id=` | 经营总览 |
| GET | `/api/stores` `/api/stores/{id}` | 门店列表与详情 |
| POST | `/api/qa/ask` `/api/qa/export` | 问数（`query / session_id / role / scope`）、导出结果 Markdown / CSV |
| POST | `/api/qa/sessions/{id}/reset`、`/api/qa/logs/{id}/feedback` | 清空会话上下文、赞踩反馈 |
| GET | `/api/qa/stats` | 问数统计（命中率、满意度、平均耗时） |
| POST | `/api/diagnosis/run`、GET `/api/diagnosis/summary` | 扫描诊断、摘要 |
| GET | `/api/diagnosis/records` `/api/diagnosis/records/export` | 诊断记录列表、按同筛选导出 CSV |
| PATCH | `/api/diagnosis/records/{id}`、POST `.../push` | 采纳/忽略、推送企微 |
| GET/PUT | `/api/diagnosis/rules` `/api/diagnosis/rules/{code}` | 规则列表、热更新（条件校验失败返回 400） |
| GET | `/api/schedule/options`、POST `/api/schedule/advice` | 排班选项、生成建议（同店同日覆盖） |
| GET | `/api/schedule/advices`、POST `/api/schedule/advice/{id}/push`、GET `.../export` | 历史建议、推送、导出 CSV（概览/班次/备货） |
| POST | `/api/review/generate`、GET `/api/review/reports[/{id}]`、GET `.../export` | 生成复盘、历史与详情、下载 Markdown |
| GET | `/api/scheduler/status` `/api/scheduler/runs`、POST `/api/scheduler/run` | 定时任务状态与下次执行时间、运行记录、手动触发（可指定 jobs / date） |
| GET | `/api/knowledge/docs` `/api/knowledge/search?q=` `/api/knowledge/docs/{id}` | 知识库与 BM25 检索 |
| GET | `/api/wecom/messages` | 企业微信推送/模拟留痕 |

## 9. 已知边界

- 演示数据为确定性合成数据（非真实经营数据），用于验证闭环与口径；接入真实 POS/库存时替换 `seed.py` 的数据源即可。
- 默认演示模式未启用登录鉴权：角色与范围由前端顶栏切换并随请求传递，服务端只做数据范围强制收窄，适合 Demo；生产需接入 SSO 并由会话推导角色与范围。
- 问数规则解析覆盖常见问法，长尾表达依赖 Dify/通义千问；未配置时可能回落到"整体概况"答案，可在 `app/services/nlu.py` 增补词表。
- `DIFY_*`、`DASHSCOPE_API_KEY`、`WECOM_WEBHOOK_URL` 需自行在 `.env` 填写；`scripts/check_integrations.py --llm` 可验证连通性。
- 定时任务运行在 Web 进程内（APScheduler `BackgroundScheduler`），适合单实例 Demo；多副本部署需改为独立 worker 或加分布式锁，避免重复执行。定时任务仅依赖进程存活，进程重启期间错过的时间点不会补跑（可调 `POST /api/scheduler/run` 手动补）。
- **LLM 问数解析准确率**受模型输出稳定性影响，本项目用两道防线收敛：一是提示词补齐相对日期表、默认时间、`超过/高于→>=`、`低于/少于→<=`、知识/排班类问题照实填指标等规则；二是 `normalize_llm_query` 的确定性护栏——问题里完全没有任何时间表述时，日期一律取系统默认（趋势近 7 天、其余数据截止日当天），不让模型自由发挥。2026-12-15 实测：`--mode rule` 46/46（100%），`--mode llm`（真实 Dify 工作流）46/46（100%，平均 5.2 s/条）；换模型或改提示词后请重跑 `eval_qa.py --mode llm --min-accuracy 95` 把关。
