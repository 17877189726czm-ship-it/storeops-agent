# Dify 接入与验收

[查看 96 个节点与 95 条连线](dify.svg)。这是供新环境导入的模板。已配置的 15A 云端副本、17C 网关以及本机 S0145 演示账号不随包提供。首次体验请先用 8020 本地模式，不要直接运行 Cloud 启动器。

模板中两个模型节点引用 qwen3.7-plus。导入后检查目标账号是否支持该模型及通义插件。更换模型后需重测意图识别和结构化输出。八个 HTTP 节点按用途区分经营知识、基础问数、指标、诊断、排班、库存、复盘和多任务查询。先测试单店，再测试追问和拒绝访问。

1. 在项目根目录运行 `python scripts/start_local_workflow.py`，等待生成 data/local_workflow.db 后停止。此处不要加 --today，严格网关读取固定文件名。
2. 在根目录创建本地文件 .env.dify-strict。设置 WORKFLOW_TOOLS_KEY 为独立随机令牌（至少 32 个字符），WORKFLOW_DIFY_USERS 为可信 Dify 用户标识到授权范围的 JSON 映射，例如 `{"demo-user":"region:华东"}`。替换示例标识，按实际权限分配。演示网关的范围上限为华东。
3. 运行 `python scripts/start_dify_strict.py`。网关默认监听 127.0.0.1:8014。容器或云端无法直接用该回环地址访问宿主机，需配置受控的网络连接。
4. 在 Dify 新应用中导入 [工作流](../dify/store_agent.yml)，检查通义模型插件与模型授权。将 API_BASE_URL 设为 Dify 可达的网关根地址，API_TOKEN 设为与 WORKFLOW_TOOLS_KEY 一致的密钥。知识检索还需配置 WORKFLOW_DATASET_ID 和 WORKFLOW_DATASET_KEY。
5. 用已授权身份查昨日营业额，追问客流，再换未授权身份重试。核对日期、范围和拒绝结果。若导入失败，记录 Dify 版本和报错，勿上传含令牌的导出文件。

已检查 YAML 结构、节点引用和空凭据。未验证目标 Dify 版本的导入兼容性。
