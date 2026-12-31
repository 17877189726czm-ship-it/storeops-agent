# Square 沙箱联调与对账

[返回首页](../README.md) · [增量同步](../app/services/square_ledger.py) · [问答规则](../app/services/square_qa.py) · [跨日测试](../tests/test_square_evaluation.py)

## 收款和净收款为什么差了 19.97 美元？

2026-12-31，测试门店按 UTC 记账。通过 Square 官方沙箱创建 6 笔订单，用测试卡模拟支付。下面是该次联调的脱敏汇总。未使用真实门店的经营数据，未产生真实资金交易。

| 订单序号 | 收款 USD | 已完成退款 USD | 净收款 USD |
| --- | ---: | ---: | ---: |
| 01 | 20.96 | 0.00 | 20.96 |
| 02 | 23.96 | 0.00 | 23.96 |
| 03 | 23.96 | 0.00 | 23.96 |
| 04 | 33.96 | 0.00 | 33.96 |
| 05 | 25.97 | 3.99 | 21.98 |
| 06 | 15.98 | 15.98 | 0.00 |
| **合计** | **144.79** | **19.97** | **124.82** |

首次回读时，第 05 笔的 3.99 美元仍在处理中，按已完成退款计算净收款为 128.81 美元。只读轮询确认退款完成后，净收款更新为 124.82 美元。退款归入原支付日。已支付订单数包含后续全额退款的订单。两笔退款都没有要求实物退回，期初 483 份，售出 21 份，回读剩余 462 份。代码不主动重复扣减库存。

## 如何复核

| 环境 | 验证内容 | 结果与边界 |
| --- | --- | --- |
| Square 官方沙箱与 MySQL | 订单、支付、退款分别回读，按交易 ID 关联 | 6 张订单、6 笔支付、2 笔退款，14 个 ID |
| 沙箱增量同步 | 首次写入、重放、核对历史批次 | 新增 6 笔，再次新增 0 笔，逐日汇总相同 |
| FastAPI + 已同步 MySQL | 同一会话切换收款、净收款、已退款、待退款、订单数、销量、库存、更新时间 | [规则问答脚本](../scripts/accept_square_qa.py) 8/8。销售同步至 02:35:28 UTC，库存读取于 02:35:42 UTC |
| 离线 HTTP 模拟 + SQLite | 31 天，每天 120 笔支付、10 笔退款，整批重放 | 3,720 笔支付全部保持不变，310 笔退款。收款 37,758.00，已退 620.00，净额 37,138.00 美元 |
| 离线连续追问 | 首轮指定日期和净收款，随后 30 轮只切换日期 | 31/31 轮同时核对日期、指标与金额。未测试最大可承载轮数 |
| Dify 可选路径 | 用模拟响应验证指标、解释代码、冲突、超时和异常输出 | 实际 Square 联动的云端通过率尚未测定。首页其他 Dify 对照使用独立数据集 |

真实沙箱的 6 笔交易用于核对业务链路。离线数据用于验证跨日及重复同步逻辑，两者均不能推算生产吞吐量。采用同一营业日部分退款与全额退款的现场记录，跨日退款由[故障与恢复用例](../tests/test_square_incremental.py)模拟。

## 离线复现

按首页安装依赖后在仓库根目录执行，无需第三方令牌。

```powershell
python -m pytest -o addopts= -p no:cacheprovider -q tests/test_square_seed.py tests/test_square_sales.py tests/test_square_sync.py tests/test_square_incremental.py tests/test_square_qa.py tests/test_square_evaluation.py tests/test_sync.py tests/test_desktop_journey.py
```

已安装 Playwright 和 Chrome 时可执行 `node scripts/check_workspace.cjs --square`，验证连续点击六项指标、新对话清空、返回原问答保留草稿。该流程使用临时数据库。

## 在独立测试门店复现

请使用专用的美国 USD 测试门店。前两条 Python 命令会向 Square 沙箱写入 12 款菜品、期初库存和测试交易。使用 [Square Developer Console](https://developer.squareup.com/apps) 的 Sandbox 凭据，按终端提示输入。保留本机 data/square 下的批次记录。勿将令牌放入命令行或提交到 Git。

```powershell
$loc = Read-Host "Square 沙箱门店 ID"
python scripts/seed_square_sandbox.py --location $loc
python scripts/square_sales.py --location $loc
```

如退款处理中，运行 `python scripts/square_sales.py --location $loc --check-only --wait 300`。仅在交易和库存全部核对后继续。后续同步只读取 Square，向应用配置的数据库写入独立表。

```powershell
python scripts/sync_square.py --location $loc
python scripts/square_incremental.py --location $loc --verify-replay
python main.py
```

首次增量读取默认从最近七天开始，可用 `--since` 指定更早的 UTC 起点。后续运行复用原进度。每个窗口最长一天，增量查询回看五分钟。当前库存单独读取。同步失败保留上次成功进度，交易与进度一起提交。若需查看同步记录，可使用同库应用的 `GET /api/sync/square/{location_id}/ledger`。

在电脑端经营问数页选择「Square 沙箱 · USD」。未启用登录时仅允许本机访问。启用登录后管理员可访问，店长和区域账号需通过 SQUARE_QA_GRANTS 显式绑定，格式为 JSON 对象，键为「用户名:角色:当前权限范围」，值为授权的 Square 门店 ID 数组。配置变更后需重启服务。

### 可选 Dify 验收

勾选 Dify 后，问题文本及上一轮指标会交给已有的 qa_parse 工作流。门店、金额、订单 ID 和库存明细无需从数据库发送给模型。请勿在自由文本中输入隐私信息。服务端校验模型选择的指标与解释代码，按数据库记录计算数值并渲染固定说明。冲突、超时或格式不符时回到规则，无法识别时澄清。更新时间始终在本地查询。

在同一门店、同一支付日仅有上述 6 笔订单且库存与示例一致时，可在配置 DIFY_BASE_URL 和 DIFY_API_KEY 后运行下列命令。日期改为实际支付日。可能产生模型调用费用。

```powershell
python scripts/accept_square_qa.py --location $loc --day 2026-12-31 --dify
```

分别统计业务值核验和模型有效参与次数。仅本地生成的 eval/reports/square-live.json 记录指标、来源、降级原因和耗时，默认不提交。
