# POS 与库存接入演示

本文演示两个模拟服务。使用自有收银系统、库存系统或 MySQL 前，请先阅读[数据来源与真实系统接入指南](docs/data-integration.md)。

## 一键运行

用项目解释器安装 requirements.txt 中的依赖。在 PyCharm 运行 `scripts/start_demo.py`，或在项目目录执行以下命令。

```powershell
python scripts/start_demo.py
```

控制台显示主服务完成启动后，访问 [数据接入中心](http://127.0.0.1:8000/#sync)。若 8000 已占用，使用 [8010](http://127.0.0.1:8010/#sync)。另需 8001、8002 空闲。按 Ctrl+C 退出脚本。不要同时启动两份。

脚本只监听本机，使用随机临时接入凭据，数据存入 `data/store_ops_http.db`。脚本关闭外部模型、真实企微和 Redis，便于在本地独立演示。原有 `python main.py` 默认保持原数据方式。需要手动运行时，三个进程共用相同的非空 SYNC_API_KEY，主服务配置 SYNC_ENABLED=true、SCHEDULER_ENABLED=true 和独立空库 DATABASE_URL。配置见 .env.example。请勿将种子库混作接入库。

```powershell
python -m uvicorn mock_services.pos.main:app --port 8001
python -m uvicorn mock_services.inventory.main:app --port 8002
python main.py
```

## 验收步骤

1. 在数据接入中心分别测试连接。首次加载默认 240 店、84 个完整历史营业日及今天，两源各 20,400 个门店日批次。首轮耗时与本机磁盘有关，生成约 300 万笔模拟订单，建议预留 500 MB 空间。
2. 立即重复增量同步，同一时间快照不新增记录。选择“指定日期补同步”，填写 S0001 和昨天日期，检查任务详情。补同步不推进全局进度，也不回退当前库存。
3. 在经营问数输入“今天营业额”“哪家店昨天营业额低、为什么”。切换到店长，输入“本店鸡腿肉库存多少”“明天本店鸡腿肉采购多少”。库存问数读取最新快照，风险按日均消耗估算，排班备货按预测订单计算。
4. 在异常诊断执行当日扫描。在排班备货生成次日建议。在经营复盘选择昨天，查看完整营业日的日报。页面数据在重新进入或刷新时更新。
5. 在任务详情中查看错误，修复上游后再次增量同步。如果仅重放历史区间，使用补同步。上游模拟数据按门店、日期和五分钟时间片确定，重放同版数据不会重复写入。

## 主服务 API

| 方法与路径 | 说明 |
| --- | --- |
| GET /api/sync/status | 开关、频率、最近快照、今日统计、最近 30 条任务 |
| GET /api/sync/tasks/{id} | 任务范围、统计、前 100 条错误 |
| POST /api/sync/test/{source} | 检查健康状态及带凭据的数据请求 |
| POST /api/sync/run | 来源 all、pos 或 inventory，方式 full、incremental 或 manual |

命令行调用示例，按控制台端口调整 URL。

```powershell
python scripts/sync_data.py --url http://127.0.0.1:8010 --source all
python scripts/sync_data.py --url http://127.0.0.1:8010 --sync-type manual --start-date 2026-12-16 --end-date 2026-12-16 --region 华东 --store-id S0001
python -m pytest -p no:cacheprovider -o addopts="" -q
```

## 上游接口和数据口径

模拟源提供 GET /health。以下 GET 路径均以 /api/v1/ 开头，需要 X-API-Key 请求头。日期使用 start_date、end_date，默认当天。可选过滤 store_id、region，分页参数 page、size，响应提供 total、more、snapshot。后续页带回 snapshot，增量使用 since。时间采用本机北京时间，演示机建议设置 Asia/Shanghai。

| 来源 | 路径 | 数据 |
| --- | --- | --- |
| POS | stores | 门店档案 |
| POS | sales/daily | 按门店日打包，含 gross、discount、refund、order_cents、hours、staff |
| POS | orders、sales/hourly、traffic | 查看同批订单、分时和客流明细 |
| 库存 | inventory | 各食材期初、入库、出库、报损、结存、日耗、成本 |
| 库存 | inventory/inbound、inventory/outbound、inventory/waste、inventory/consumption | 分项查看流水 |

主服务只需拉取 stores、sales/daily、inventory。订单金额以分传输，实收等于毛额减优惠和退款，同时核对订单及小时汇总。订单键为营业日、门店、序号。库存流水按营业日、门店、食材汇总，核对期初加入库减出库减报损等于结存。报损金额等于各食材报损量乘单位成本后求和。接入真实系统需适配企业字段、订单 ID、时间戳、计量单位和更正语义。

## 调度与边界

- 默认每 5 分钟同步 POS，每 15 分钟同步库存并执行当日诊断。跨日更新门店档案，00:30 重读昨日数据，07:30 执行昨日诊断及集团日报。自动任务要求服务持续运行。
- 未闭店时，历史同星期基线按相同截止小时累计，当小时按已过分钟比例估算，历史损耗按营收比例估算。排班仅使用完整日，优先用历史分时客流，缺少明细时回退店型模板。
- 单进程锁避免任务重叠。上游超时或可重试状态最多重试三次，间隔 1、2、4 秒。每页提交一次，部分失败不推进全局进度。修复后重跑会跳过已写入的相同或更早版本。上游历史更正应提供更新版本。当前模拟服务只生成固定历史快照。
- 接入任务按来源独立提交，POS 与库存可能有短暂时间差。状态页的错误数包括请求错误和不合格批次。该版本用于本机演示，尚未实现跨进程锁和管理接口身份认证，请勿公开到外网。
