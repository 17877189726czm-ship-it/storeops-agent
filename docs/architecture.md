# 从问题到经营建议

## 店长追问「那客流呢」

1. [页面](../static/js/views.js)将本轮问题、会话、选择的角色与范围送至 /api/workflows/run?local_only=true。登录模式通过 [auth.bind_question](../app/auth.py) 绑定身份。演示角色切换不提供生产身份保证。
2. [工作流](../app/services/workflows.py)读取最新营业日和会话。角色、范围、运行模式或最新日期变化会舍弃旧上下文。等待澄清的状态缓存 600 秒，正常会话 3600 秒。此缓存保存上下文，不能据此推断营业额命中 Redis。
3. [日期和指标解析](../app/services/nlu.py)配合[追问规则](../app/services/dialogue.py)确定继承范围。遇到缺失名次或未同步日期，提示补充信息。店长明确查询其他门店会被拒绝。
4. [业务工具](../app/services/tool_executor.py)与[指标服务](../app/services/metrics.py)处理查询。预定义工具限制可调用范围。诊断结合已有指标提出待核实因素，库存和未来排班属于建议。
5. 经营问数返回结构化图表、回答和步骤。展开执行记录可看规则与工具耗时。三个阶段覆盖日期和会话、规则处理、工具执行与汇总，不含 HTTP 传输及最后的日志提交。工具明细可能嵌套，不要重复求和。没有执行的模型、SQL 或 Redis 不会显示虚构耗时。

## 云端与异常恢复

云端请求从 /api/workflows/chatflow 进入 [Chatflow 服务](../app/services/chatflow.py)。[严格网关](../app/dify_strict_gateway.py)以受信服务令牌及用户映射收窄范围。查看[工作流全图](dify.svg)和[超时恢复说明](development/PHASE19B.md)。连接中断时先确认服务端是否已处理，避免重复操作。

## 知识与业务数据

[知识检索](../app/services/knowledge.py)将制度按段和句切分，用 BM25 与语料共现矩阵投影召回，再按正文和标题覆盖等特征重排。大语料受矩阵大小限制，可能退回词项检索。与财务系统、外部向量库无关。数值对账走业务查询，制度解释需核对原文。
