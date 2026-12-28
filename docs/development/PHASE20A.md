# 20A · 代码审查与交付检查

## 结果

本机静态检查、离线业务评测、前后端回归和 Compose 配置验证通过。覆盖 main.py 与 app、scripts、dify、mock_services、tests 下的 177 个 Python 文件，以及 static/js 下的 7 个自有脚本。Python 文件做编译与顶层重复定义检查，应用和脚本另做未使用导入扫描。检查未执行导出包内代码。该范围不包含第三方库源码逐行审计。

| 发现 | 处理 | 验证 |
|---|---|---|
| 导入冗余 | 清理 8 个文件中的 16 个未使用导入，合并问数服务的重复模块导入 | 复查导入引用和全量测试 |
| 健康接口返回原始异常 | 保留 degraded 状态，使用固定提示，隐藏数据库错误原文 | 模拟内部异常并检查响应 |
| 本地配置与数据排除规则按文件列举 | Git 与 Docker 排除 data、backups、环境配置和生成的评测报告，保留 .env.example | 检查规则及 Git 忽略示例 |
| Compose 发布端口未限定本机 | Web 8000、MySQL 3306、Redis 6379 均绑定 127.0.0.1 | 使用 .env.example 解析配置并核对三个 host_ip |
| 自动化流程只有 Python 测试 | 增加自有前端语法、交互测试和离线质量评测 | 本机命令通过，未触发远程 CI |

保留历史阶段脚本、Dify 节点、导出备份、演示数据库和本机配置。原 17C 进程及 ngrok 未重启。Compose 端口设置在创建或重建容器后生效，其他设备不能再直接使用宿主机局域网地址访问这些端口。Compose 中仍有本地演示用的数据库默认口令，不应用于公网部署。本次未构建镜像或启动容器。

## 复测

在项目根目录运行以下命令。全量回归包含 [交付检查](../../tests/test_delivery.py) 和健康接口异常脱敏用例。

```powershell
python scripts/check_dify_15i.py
python scripts/eval_phase18.py --baseline eval/phase18_baseline.json --out eval/reports/phase20a.json
docker compose --env-file .env.example config --quiet
```

2026-12-28 本机通过 491 项 Python、19 项前端测试和两组业务验证。第 18 阶段 8 项质量指标通过，540 次热检索输出指纹与基准一致。详见本机评测结果（本地生成文件，未随包分发）。生成的报告目录不随 Git 提交，其他环境需重新运行。
