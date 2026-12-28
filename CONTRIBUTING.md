# 复现与贡献

使用 Windows、Python 3.13 及 Node.js 22 或更高版本。新建虚拟环境，按[首页](README.md)安装 Windows 锁定依赖并激活。其他平台从 requirements.txt 解析兼容版本。

~~~powershell
python scripts/check_distribution.py
python -m pytest -p no:cacheprovider
node --test (Get-ChildItem tests/qa_*.test.cjs).FullName
python scripts/eval_phase18.py
~~~

修改工作流后运行 `python scripts/check_distribution.py --diagram` 重新生成图。不要上传运行密钥、快照、带个人信息的报告或未经检查的导出包。补充问题、预期、修改前后的实际行为和对应测试。安全问题按[安全说明](SECURITY.md)处理。

维护者可在干净提交上执行 `python scripts/package_release.py`，要求 8020 空闲。私有仓库发布标签会触发远程验证与附件发布。请核对发布权限后再推送标签。
