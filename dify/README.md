# Dify 工作流接入说明（门店经营智能体）

后端已内置「Dify 优先 → 通义千问 → 规则兜底」三级降级，见 `app/services/llm.py`。
不配置任何 Key 也能完整跑通 Demo（走规则模板）；配置后同一套接口自动切换为 Dify 工作流。

## 1. 后端调用契约（固定，不需要改代码）

```
POST {DIFY_BASE_URL}/v1/workflows/run
Authorization: Bearer {DIFY_API_KEY}
Content-Type: application/json

{
  "inputs": {
    "task": "qa_parse | qa_narrative | schedule_summary | review_report",
    "query": "本轮的用户问题 / 事实数据",
    "context": "后端拼好的完整提示词（含角色、口径、JSON Schema、few-shot）"
  },
  "response_mode": "blocking",
  "user": "store-ops-demo"
}
```

- 后端从 `data.outputs` 中依次尝试 `text` / `answer` / `result` / `output` / `report` 字段取值。
- 后端首次调用会 `GET {DIFY_BASE_URL}/v1/info` 自动探测应用类型（workflow / chat），也可用 `DIFY_APP_TYPE=workflow|chat` 显式指定。
- 若搭建的是 **Chatflow / Chatbot（chat 应用）**：请求发往 `/v1/chat-messages`，`query` 为提示词正文，`context` 为空，回答取 `answer`。

## 2. 在 Dify 中搭建工作流（约 5 分钟）

> 以 cloud.dify.ai 新版编辑器为例。后端只认三个**输入变量名** `task` / `query` / `context`，以及一个**输出变量名** `text`。

### 2.1 工作流应用（Workflow，mode = workflow）

1. **点画布上的「开始」节点**（不是「用户输入」节点），在右侧「输入字段」点 `+` 依次添加 3 个字段（变量名必须完全一致，建议都勾选必填）：

   | 变量名 | 显示名 | 类型 |
   | --- | --- | --- |
   | `task` | 任务类型 | 文本（Text） |
   | `query` | 本轮输入 | 段落（Paragraph） |
   | `context` | 完整提示词 | 段落（Paragraph） |

   > 截图里右侧面板显示的是「用户输入」节点的字段（`userinput.files`），不是开始节点，所以要先点中「开始」。

2. **删除画布上默认的「用户输入」节点**：它用于工作流中途暂停等用户填表，API 一次性调用用不到，保留会卡住流程。删除后从「开始」节点右侧 `+` 直接接 LLM 节点。

3. 添加 **LLM** 节点：
   - **模型**：先在「设置 → 模型供应商」配好可用模型。用你自己的 Qwen 兼容网关时，供应商选 **OpenAI-API-compatible**，API Base URL 填 `https://maas.qianwenaiapi.com/compatible-mode/v1`，模型名填 `qwen-plus`，Key 用同一个 `sk-...`。拉不到模型列表就手动填模型名。
   - **SYSTEM**：`你是连锁餐饮集团的门店经营分析助手。严格遵循用户消息中的全部指令、口径与输出格式，只输出被要求的内容，不输出任何解释。`
   - **USER**：在输入框打 `/` 或 `{`，选择「开始 → context」变量（插入后形如 `{{#start.context#}}`）。
   - 温度 `0.2`；最大输出 tokens `2000`；关闭记忆（Memory）。

4. 添加 **结束** 节点：输出变量名 `text`，值引用 LLM 节点的 `text` 输出（也可以用「输出」节点，变量名同样叫 `text`）。

5. 右上角「发布 → 运行」自测一次：`task=qa_narrative`、`query=你好`、`context=请用一句话回复 OK`，能出结果即通。

6. 左侧「访问 API」→ 创建 API 密钥（`app-...`），并记下页面上的 API 服务器地址（通常是 `https://api.dify.ai/v1`）。

### 2.2 Chatflow（聊天助手 / 对话流，mode = advanced-chat）

如果这个应用是对话流，不需要 `task/query/context` 输入字段：后端会自动改走 `/v1/chat-messages`，把「任务 + 上下文 + 用户输入」整段放进 `query`。

1. 保留默认开始节点，删掉会暂停等待用户填表的「用户输入」节点。
2. LLM 节点：SYSTEM 同上；USER 选系统变量 `{{#sys.query#}}`；温度 `0.2`，最大输出 `2000` tokens。
3. 发布 → 访问 API → 创建 Key。

### 2.3 把地址与密钥写入项目根目录 `.env`

```dotenv
DIFY_BASE_URL=https://api.dify.ai        # 填「访问 API」页面的服务器地址并去掉 /v1；不是浏览器里的 cloud.dify.ai
DIFY_API_KEY=app-xxxxxxxxxxxxxxxx
DIFY_APP_TYPE=auto                        # auto / workflow / chat
```

7. 重启服务后，打开首页左下角「运行状态」卡片或访问 `/api/meta`，`llm.mode` 变为 `dify` 即接入成功；
   若 Dify 调用失败会自动降级到通义千问 / 规则模板，失败原因见 `/api/meta` 的 `llm.last_error`。

## 3. 后端会发来的提示词（便于在 Dify 里调试）

提示词由后端动态生成，无需在 Dify 里重写，核心包括：

| task | 触发场景 | 提示词要点 | 代码位置 |
| --- | --- | --- | --- |
| `qa_parse` | 问数自然语言解析 | 你是问数解析器，只输出符合 JSON Schema 的对象：意图（metric_rank / metric_trend / metric_compare / metric_query / diagnose / knowledge / schedule）、指标、时间范围、过滤条件、阈值条件、排序与条数；附口径约束「营业额=POS 实收、客单价=营业额÷订单量…」与 few-shot 示例、上轮上下文 | `app/services/nlu.py::build_parse_prompt` |
| `qa_narrative` | 问数结果解读 | 把「分析草稿 + 事实 JSON」改写为结论先行的中文解读，保留全部门店名、数字、时间与口径，不编造 | `app/services/qa.py::ask` |
| `schedule_summary` | 排班备货说明 | 基于结构化事实（预测、班次缺口、备货风险）生成≤260 字店长说明；模型若复述 JSON 自动回退规则模板 | `app/services/scheduling.py::compute_advice` |
| `review_report` | 经营复盘「智能解读」 | 只生成 2–3 条核心提示（≤160 字）插入报告开头；正文表格、数字与口径由确定性模板保证，不再整篇重写 | `app/services/review.py::generate_review` |

## 4. 快速自检

```bash
python scripts/check_integrations.py
```

脚本会打印当前数据层、缓存、大模型（含一次真实的 Dify/通义千问连通性调用）与企业微信的配置状态。

## 5. 没填 Dify 时的兜底行为

| 能力 | 兜底实现 |
| --- | --- |
| 问数解析 | `parse_with_rules` 规则解析（时间/指标/区域/城市/店型/条件/排名/意图全部支持，含多轮追问继承） |
| 问数解读 | 确定性模板生成 Markdown（含图表配置、数据表、口径脚注） |
| 排班说明 | `compute_advice` 规则模板 summary |
| 复盘报告 | `generate_review` 规则模板 Markdown |
| 企业微信推送 | 未配置 Webhook 时模拟推送并落库 `wecom_messages` 留痕，页面可查看消息内容 |
