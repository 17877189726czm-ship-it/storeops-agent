# 20C · Windows 源码交付与离线验收

包名末尾是本地 Git 提交号前十位。ZIP 包含源码、工作流模板、启动入口和测试，需要另行安装依赖。保留 ZIP 旁的 .sha256 文件。

## 接收方

1. 在 ZIP 所在目录打开 PowerShell，运行以下校验。结果为 True 后再完整解压。目录中有多个版本时请指定目标文件名。

```powershell
$zip = Get-Item .\StoreOps-*.zip
if ($zip.Count -ne 1) { throw '请指定单个 ZIP' }
(Get-FileHash $zip.FullName -Algorithm SHA256).Hash -eq ((Get-Content ($zip.FullName + '.sha256')) -split ' ')[0]
```

2. 在解压后的项目根目录，用 Python 3.13 创建虚拟环境并安装依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\StoreOps-Local.cmd
```

3. 打开 [本地经营问数](http://127.0.0.1:8020/?mode=local#qa)，按页面显示的日期查询营业额。使用 StoreOps-Stop.cmd 正常退出。

云端版依赖另行配置的身份、数据库快照和密钥。见 [20B 切换流程](PHASE20B.md)。本包不含运行环境和私有配置，不能替代数据库备份。

## 维护者

私有仓库推送形如 `v1.0.0` 的版本标签后，GitHub Actions 先跑回归，再打包并复验解压副本。发布任务创建草稿、上传两个附件并下载比对，全部通过才正式发布。普通分支推送和拉取请求只运行测试。发布前更新 CHANGELOG.md。若留有失败草稿，请检查日志和附件，避免覆盖已发布的版本。

在已提交的干净仓库中执行 `python scripts/package_release.py`。需要 Git、Python 项目依赖、Node.js 和空闲的 8020 端口。脚本只打包指定提交，检查归档路径，在临时目录复验本地预检、Python 回归、前端交互和离线业务评测。全部通过后输出至 data/releases。归档路径检查不能发现源码内误写的所有凭据，发布前仍需审查变更。
