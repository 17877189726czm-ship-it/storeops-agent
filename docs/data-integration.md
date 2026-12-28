# 数据来源与真实系统接入指南

先用[模拟服务](../SYNC.md)走通接入流程，再用一个已授权的测试门店对账。当前实现提供通用 HTTP 接口约定，未针对特定 POS 厂商做生产验收。

## 1. 区分数据来源和存储

| 数据 | 来源与限制 |
| --- | --- |
| 默认看板 | [种子脚本](../app/seed.py) 按默认随机种子 42 生成 240 店 × 84 天的日指标。20,160 是门店日记录数，不能当作订单量。 |
| 同步演示 | [模拟上游](../mock_services/source.py) 生成门店、订单、分时客流和库存。默认包括前 84 天及当天，所以每个来源有 240 × 85 个门店日批次。演示库为 data/store_ops_http.db。 |
| 企业接口 | 实际数据由使用者提供。POS 负责门店档案、销售和分时数据，库存系统负责食材结存与流水。HTTP 来源标记只说明经过接口同步，模拟服务也会产生这个标记。 |
| 规则、知识与建议 | [启动逻辑](../app/main.py) 在接入模式调用 seed_reference 初始化示例规则和知识。请核对制度、损耗阈值、店型及食材单位。缺少分时明细时排班可能采用店型模板，不能将估算当成实测。 |

## 2. 准备独立的 MySQL 应用库

请数据库管理员提供一个新的、使用 utf8mb4 的测试库和专用账号。应用会[创建缺少的表](../app/database.py)，账号需在该库内具备初始化和业务读写所需权限。不要使用 POS 生产库或管理员账号。已有种子数据的库不能直接切换到同步模式。

在项目根目录参照 [.env.example](../.env.example) 编辑本地 .env，保留已有配置的备份。以下值需要替换，不要提交真实地址或凭据。

~~~dotenv
DATABASE_URL=
DB_BACKEND=mysql
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DB=storeops_pilot
MYSQL_USER=storeops_app
MYSQL_PASSWORD=
AUTO_SEED=false
SYNC_ENABLED=false
SCHEDULER_ENABLED=false
HOST=127.0.0.1
~~~

填写密码后运行 `python main.py`，检查启动输出的数据层为 mysql，并在目标库中核对表是否已创建。此时没有经营数据是正常的。停止服务后再配置同步。如果只想用 MySQL 体验合成数据，另建演示库并仅在演示库启用 AUTO_SEED。

**连错库时先查配置。** [连接逻辑](../app/config.py) 优先使用非空 DATABASE_URL。检查终端环境变量和 .env。auto 模式缺少用户名或密码时可能回退到 SQLite。不要在日志或截图中展示完整连接串。

## 3. 适配上游接口

若厂商只提供 MySQL 表，可由企业在内网通过只读账号查询获授权的视图，编写适配服务，按下表返回 JSON。厂商采用签名、OAuth 或不同密钥时，也可在适配服务中转换。当前[客户端](../app/integrations/client.py)向两个来源发送同一个 X-API-Key，只应配置受信任的服务。

| GET 路径 | 提供方 | 必须核对的内容 |
| --- | --- | --- |
| /health | 两端 | 供连接测试检查服务状态 |
| /api/v1/stores | POS | 稳定且唯一的门店 id，区域、门店名、座位、桌数及人员编制等。两个系统使用相同门店编码。 |
| /api/v1/sales/daily | POS | 每店每日一批。gross、discount、refund 和 order_cents 均用整数分。hours 包含小时、订单量、客流和实收分。 |
| /api/v1/inventory | 库存 | 每店每日一批。items 包含食材、单位、期初、入库、出库、报损、结存、日耗和成本。 |

完整必填字段见 [Shop、Sales、Stock 校验模型](../app/integrations/schemas.py)。订单金额数组需要稳定的顺序，现有订单按营业日、门店和序号识别。若需按厂商原始订单号追踪跨日退款，应先扩展映射与更新逻辑。食材名称和单位必须匹配[项目目录](../app/defaults.py)，接入前做好单位换算。不要把缺失客流直接填成零。

业务接口使用 page、size 分页，返回 code（成功为 200）、data、total、more、snapshot。支持 start_date、end_date、region、store_id 过滤，后续页保持同一 snapshot。增量请求使用 since。每个销售和库存批次包含 store_id、biz_date、updated_at，历史更正需提供更新版本。先与门店确认营业日切分、时区和跨日退款归属。

## 4. 小范围试跑

先让适配服务只返回一家测试店。在上一步的 .env 中替换同名配置，填入双方约定的密钥及根地址，地址末尾不要重复添加 /api/v1。

~~~dotenv
SYNC_ENABLED=true
SYNC_API_KEY=
POS_URL=https://pos-adapter.example.invalid
INVENTORY_URL=https://inventory-adapter.example.invalid
SEED_DAYS=1
SCHEDULER_ENABLED=false
AUTO_SEED=false
~~~

运行 `python main.py`。**即使关闭定时任务，开启同步后启动仍会主动拉取数据。** 首次无同步进度时，SEED_DAYS=1 请求昨天至今天。空库未取得 POS 日指标时启动会失败。不要通过开启种子数据绕过问题。

1. 在[接入中心](http://127.0.0.1:8000/#sync)分别检查两个来源的任务和错误。POS 成功不能证明库存也成功。
2. 用昨天已闭店的数据对账。例如毛额 10,000 分、优惠 500 分、退款 200 分，实收应为 9,300 分，即 93 元。订单金额合计、分时合计和日报实收应一致。
3. 核对同单位库存。例如期初 10 kg，入库 5 kg，出库 3 kg，报损 1 kg，结存应为 11 kg。
4. 重放相同快照，确认无重复入账。再更正一笔测试数据并更新 updated_at，按[指定日期补同步](../SYNC.md)复核。部分失败可能已写入前几页，修复后需重新对账。
5. 对账通过后再扩大范围。已有增量进度时，拉长 SEED_DAYS 不保证补齐历史，请显式补同步。需要自动调度时启用 SCHEDULER_ENABLED，默认 POS 每 5 分钟、库存每 15 分钟。

出现异常时先停服务，保留脱敏任务记录。将 SYNC_ENABLED、SCHEDULER_ENABLED 和 AUTO_SEED 均设为 false，再检查目标库。关闭同步不会撤销已提交的数据。

## 5. 对外提供服务前

默认演示仅限本机。上线前验证同步管理接口的鉴权及门店隔离，限制网络访问，避免多个进程重复调度。先确认数据授权、备份恢复和日志脱敏，再决定哪些字段允许传给外部模型。不要把会员联系方式、支付明细、数据库备份或真实令牌放进公开仓库。
