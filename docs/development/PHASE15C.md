# 15C · 从经营分析到建议处理

## 已交付

沿用 15A 独立 Web 和 8014 网关，无需改 Dify 或发布应用。代码生效需要重新启动 8016，启动时由 init_db 在当前库创建 chatflow_decisions 表。Web 仍使用 data/phase15a.db，旧对话没有新增的建议与指标快照，建议从新会话验收。

- app/services/chatflow_actions.py 根据 13B、13C、13D、13E、13F 已知输出格式和当前账号范围生成追问。诊断后默认建议演示自然日的次日排班，备货沿用排班日期。库存按数据截止日查询。目标日期超出网关预测范围时隐藏相应入口。未匹配的回答仍保留正文。
- app/services/chatflow.py 在问数日志保留当时的表格和建议类型。app/api/chatflow_actions.py 通过登录身份、授权门店及会话编号核对记录。app/auth.py 和 app/main.py 注册受限路由。
- static/js/qa-actions.js、views.js、core.js、static/index.html 和样式实现建议处理、历史、整段报告及手动重试。权限错误仅提供修改入口，网络、限流或服务器异常可手动重新发送。不会自动重试。
- 点赞和点踩评价回答质量。采纳、不采纳和撤销单独记录店长意向，不自动调班、下单、推送，不纳入原异常诊断处置率。建议记录显示该账号在本店最近 20 次操作，撤销也保留历史。会话报告按各条建议最新状态导出。

## 接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | /api/workflows/chatflow/{log_id}/decision | session_id 与 decision，允许 adopt、decline、undo |
| GET | /api/workflows/chatflow/decisions | 最近操作，按新到旧 |
| POST | /api/workflows/chatflow/report | 仅需 session_id，返回 Markdown 附件 |

## 本地验证

- python -m pytest -p no:cacheprovider 通过 427 项。
- node --test tests/qa_actions.test.cjs tests/qa_visual.test.cjs 通过 5 项，覆盖事件模拟、重复点击、失败不误报、报告请求、图表切换与下钻。
- python scripts/start_dify_web.py --check 通过。
- python scripts/check_dify_15c.py 通过。临时库以 S0145 登录，使用本地计算与 Dify 节点代码模拟云端回复，核对五步操作、三条采纳、报告和会话隔离，不请求真实云端。

## 浏览器验收（用户已确认 10 项全部通过）

用户完成 15C2 复测，确认问数、诊断、采纳、撤销、排班、备货、库存、建议记录、会话报告和跨店拦截均符合预期。以下保留复验步骤。

只停止 8016，在项目根目录执行 python scripts/start_dify_web.py。保留 8014 和 ngrok。访问 http://127.0.0.1:8016/?mode=chatflow&v=15c1#qa 并强制刷新，使用 demo15a 和本次终端密码登录。确认工具栏显示 15C。

1. 输入“查询S0145在2026年12月17日的营业额”，核对 5,682.49 元及图表。点击诊断 2026-12-17 营业额。
2. 诊断回复中点击采纳，再点撤销和不采纳。对回答点赞，处理状态应保持不采纳。打开建议记录，核对三次操作。
3. 点击生成 2026-12-24 排班。核对早班、晚班和高峰支援后点击采纳。
4. 在排班回复中生成 2026-12-24 备货建议，再核对 2026-12-19 库存。确认目标日和快照日没有混用。
5. 点击导出会话报告，确认包含五轮回复、指标明细、评价和最新采纳状态。该操作只下载到本机。
6. 新对话不应导出旧报告。询问 S0013 应拒绝并允许修改问题，原有草稿不应被覆盖。问 8.2 折审批制度应显示引用，无采纳按钮。
7. 重新登录后核对建议记录仍在。若某一步只有正文，请记录该步的标题、日期和节点名称，勿发密钥。
