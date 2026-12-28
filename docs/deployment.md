# 运行与排查

| 症状 | 先检查 |
| --- | --- |
| 8020 打不开 | 在项目根目录运行 StoreOps-Status.cmd。端口被其他应用占用时不要强杀进程。 |
| 问昨天没有数据 | 对照页面数据截止日，改用明确日期。演示库首次启动后会复用。 |
| 门店超出范围 | 核对页面角色及所属区域。切换角色后重新提问，不要绕过范围校验。 |
| 云端无法导入 | 对照[工作流说明](dify.md)核对插件、模型、服务地址和权限映射。 |
| 未看到桌面窗口 | 服务启动成功后手动打开[本地页](http://127.0.0.1:8020/?mode=local#qa)。 |

## Docker 演示

在单独解压的干净目录使用示例配置。需要 Docker Compose v2，8000、3306 和 6379 不能被占用。默认数据库口令仅用于演示，不得复用于实际环境。

~~~powershell
docker compose --env-file .env.example config --quiet
docker compose --env-file .env.example up -d --build
docker compose --env-file .env.example ps
Invoke-RestMethod http://127.0.0.1:8000/api/meta
~~~

首次建库需等待服务就绪。在[经营问数](http://127.0.0.1:8000/?mode=local#qa)提问，检查数据库和缓存容器状态。失败时查看 docker compose logs app。结束时用 `docker compose --env-file .env.example down`，保留数据库卷。Compose 默认开启模拟数据初始化。不要连接企业生产库。

## 其他环境

[Windows 启动与停止](development/PHASE20B.md) · [校验 ZIP](development/PHASE20C.md) · [模拟同步](../SYNC.md)。开发时可在独立环境安装 requirements.txt 后执行 python main.py，默认 8000，读取本地 .env，勿与容器同时占用端口。
