# 0.3.0 候选版本检查表

本页用于从源码复核候选版。审阅范围、兼容性变化和回退方法见[合并说明](internal/merge-0.3.0.md)。包版本号不能证明已发布。实际发布流程和失败恢复见[发行与版本管理](releasing.md)。

## 本地验收

1. 在干净检出中记录 `git rev-parse HEAD` 和 `python --version`，核对 [pyproject.toml](../pyproject.toml) 与 [运行时版本](../agent_immunity/__init__.py) 都是 `0.3.0`。
2. 按[中文首页](../README_zh.md)新建环境，安装本地源码。确认只发现 `read_file`，读到预期文本。检查 `--config` 输出能解析成 JSON，解释器和示例路径指向当前环境。示例文件需要保留在仓库内。
3. 在 Windows 运行 `powershell -ExecutionPolicy Bypass -File .\verify.ps1`，在 Linux 或 macOS 运行 `bash verify.sh`。记录跳过项和原因。A14、W11 仍是[已有能力边界](benchmark_guide.md)。
4. 在安装了 `build` 的环境中用 `python -m build --outdir dist` 构建到空目录，然后运行 `python scripts/check_dist.py dist`。核对 wheel 与 sdist 的内容、Python 版本约束、核心零依赖、唯一可选依赖 `interop`、两次独立安装、示例读取、西文管道帮助、演示及 `SHA256SUMS`。
5. 草稿阶段运行 `python scripts/check_release_notes.py 0.3.0` 应因[变更记录](../CHANGELOG.md)的“待发布”标题退出 1。正式定稿时填写实际日期，重新运行并核对输出摘要。
6. 按[贡献指南](../CONTRIBUTING.md)运行质量检查。全仓 `python -m ruff check .`、mypy 和 Bandit 中高风险检查均须通过。
7. 在独立环境中按[互操作指南](interop.md)复验两个上游。只读文件服务预期通过；时区服务升级预期提示两个新增字段，故意错用旧观测并要求新版字段时应判错。核对实际安装的上游版本，不能仅依赖握手版本。

## 证据适用范围

| 项目 | 范围 | 合并前核对 |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Windows、Ubuntu、macOS，Python 3.10 至 3.14 | 核对目标提交的实际作业结果，记录缺失平台或跳过项 |
| [宿主接入](../results/hosts/2026-12-10/README.md) | Windows、Python 3.12.10，Codex CLI 0.167.0-alpha.3.2、Inspector 2.14.0、Python SDK 1.30.0 | 对照报告中的源码和环境，若修改握手、发现或重连行为，复跑相应链路 |
| [本地模型对照](../results/llm/2026-12-10/README.md) | 提交 `0d214b4`，8 个场景、2 个种子、32 次运行 | 分开统计任务完成、实际违规调用和没有发起调用的场景 |

## 发布前仍需确认

- 单独核对 [Codex 试点](../.github/workflows/codex-time-pilot.yml)和[容器验收](../.github/workflows/container-deployment.yml)的运行记录。这两项独立于 `verify` 矩阵。
- 核对目标主线提交、CI 结果、版本号、最终说明及远端版本占用情况。不要再次使用已发布的版本号。
- 按[维护者流程](releasing.md)核对授权和标签。推送标签会触发外部发布，本地验收不包含此操作。
