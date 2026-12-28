# 第17B阶段 · MySQL 与 Redis 数据层验收

## 结论

本机隔离验收通过。MySQL 8.4.11 使用临时数据目录、随机回环端口和一次性密码，Redis 7.0.15 在 WSL Ubuntu 中仅监听回环 16379。两者均已退出。未迁移现有数据库，未更改 8016 演示启动方式，未调用云端模型。

只读访问 data/local_workflow.db，复制截至 2026-12-19 的 240 家门店、20,160 条日指标和 64 条诊断记录。其余表为空。三个范围的当日营业额均与 SQLite 按分核对，冷热请求完整结果在各自范围内一致。

## 总览实测

以下是服务函数耗时，单位为毫秒。包含 SQLAlchemy 会话使用与关闭、MySQL 及 Redis 访问，不含线程池排队、HTTP、浏览器和模型。按门店或区域过滤调用 get_overview，未模拟账号登录。每格 24 次，共 216 次，P95 取升序第 23 个值。冷缓存每轮先使总览和诊断失效，失效耗时在计时外。MySQL 数据页可能已预热。

| 范围 | 单线程冷 P95 | 单线程热 P95 | 四线程热 P95 | 每次 SQL 冷→热 |
|---|---:|---:|---:|---:|
| S0145 | 62.71 | 2.44 | 4.46 | 18→1 |
| 华东 40 店 | 115.85 | 2.14 | 5.36 | 17→1 |
| 集团 240 店 | 164.76 | 3.31 | 5.46 | 17→1 |

[最终原始记录](../17b_final.json)中，144 次热请求全部命中，仍需一次查询获取最新营业日。统计 SQLAlchemy 执行的业务 SQL，未统计驱动连接探活。单线程热 P95 均低于冷 P95。四线程结果描述预热后表现，不作为生产吞吐承诺。

[首次试跑](../17b_results.json)中，首组单店四线程热 P95 为 54.39 ms。之后将热读移出加载锁，并在测试开始前预热四个数据库连接。两次运行条件不同，无法把差异归因于单一优化。

8 个工作线程发起 32 次同键诊断请求，只有一次缓存未命中。验证了两个 Redis 客户端之间的失效传播和 1 秒 TTL 过期，主缓存错误 0 次，测试结束时借出数据库连接 0 个。加载锁仅在单进程内有效。显式门店列表绕过诊断共享缓存。Redis 不可用时沿用进程内回退，恢复 Redis 后需重启该进程，故障期间不保证跨进程缓存一致。

## 配置和升级

- [连接配置](../../.env.example)及 [Compose](../../docker-compose.yml) 支持按进程设置 MYSQL_POOL_SIZE、MYSQL_MAX_OVERFLOW、MYSQL_POOL_TIMEOUT、MYSQL_IO_TIMEOUT、REDIS_MAX_CONNECTIONS。默认 MySQL 常驻上限 10，额外 20，等待 10 秒，读写各 30 秒。Redis 上限 32，连接池等待 1 秒。多进程部署须按进程数核算总连接数。
- DATABASE_URL 优先于分项 MySQL 参数。MySQL 分项账号密码可含空格和特殊符号。Compose 配置已通过解析，未启动 Docker 服务。当前独立演示入口继续保留 SQLite。
- MySQL 新建 daily_metrics 的 revenue、waste_cost 使用 DOUBLE 减少单精度舍入误差。create_all 不修改存量列，旧库升级前应先备份、核对列定义并另行迁移。DOUBLE 仍为浮点数，不能恢复已损失精度。
- 测试未覆盖持久化恢复、真实生产负载或长时间压力。

## 本机复测

在项目根目录执行。第一条使用本次保留在 data/redis17b 的 Ubuntu 解包文件，不安装系统服务。确保 16379 空闲，在单独终端运行，六分钟后自动退出。

```powershell
wsl -d Ubuntu -- sh -c "cd data/redis17b && LD_LIBRARY_PATH=./usr/lib/x86_64-linux-gnu timeout 360 ./usr/bin/redis-server --bind 127.0.0.1 --port 16379 --appendonly no --save '' --daemonize no"
```

另一终端运行。临时实例初始化期间无外部监听，正式启动通过 init-file 设置一次性口令。脚本不加载 .env，仅清理随机前缀内的测试键。可添加 --output 指定新的 JSON 文件名。

```powershell
python scripts/bench_phase17b.py --mysqld D:\musql\bin\mysqld.exe
python scripts/check_dify_15i.py
```

全量离线回归通过 454 项 Python、15 项 Node，包含 9 项新增数据层测试。此回归使用独立 SQLite 测试库，与上述真实双服务验收分开执行。
