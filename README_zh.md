# Agent Immunity

[English](README.md) · [接入指南](docs/mcp_integration_zh.md) · [威胁模型](docs/architecture.md) · [变更记录](CHANGELOG.md)

给本地 MCP 客户端加一层默认拒绝的工具代理。例如，上游提供读文件、写文件和查询 Python 版本三个工具，你可以只让客户端看见 `read_file`，并把读取范围限制在一个目录。

当前源码版本为 **0.3.0 开发预览**。核心运行时只需要 Python 3.10+ 标准库，支持 MCP `2025-06-18` 的 stdio 工具子集。请信任并审查上游程序，代理没有操作系统级隔离能力。

命令行默认使用英文。把 `--lang zh` 放在最前面，可查看中文帮助、交互授权提示和排障说明，例如 `agent-immunity --lang zh explain ARGUMENTS_DENIED` 或 `agent-immunity-drill --lang zh --help`。也可显式指定 `--lang en`。网关发给 MCP 客户端的拒绝说明和协议错误固定为英文。上游工具内容保留原有语言。

## 跑通第一次读取

**已安装软件包**时，在该环境直接运行 `agent-immunity --lang zh demo` 即可体验六次调用，无需下载源码。安装候选 wheel 的步骤见[发行包说明](docs/doctor_zh.md#安装与获取发行包)。

**要运行文件读取示例**，请从[源码仓库](https://github.com/inco308/agent-immunity)获取对应版本，在仓库根目录执行下列命令。安装包不含 `examples/`。安装完成后的示例无需模型、网络或客户端配置。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -I examples/quickstart.py --lang zh
.\.venv\Scripts\python.exe -I examples/quickstart.py --lang zh --config
```

**Linux / macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -I examples/quickstart.py --lang zh
.venv/bin/python -I examples/quickstart.py --lang zh --config
```

第三条命令会启动代理和本地示例上游，完成握手，确认只发现 `read_file`，再读取 [hello.txt](examples/readonly/hello.txt)。成功时会看到 `PASS  read_file(hello.txt) -> Hello from Agent Immunity!`。

最后一条命令只输出 JSON。把 `command` 和 `args` 放到客户端的一个新 stdio 服务条目中，然后重新连接并读取 `hello.txt`。脚本不会修改客户端。配置使用本机绝对路径，移动仓库或重建环境后请重新生成。

[只读策略](examples/readonly.json)允许读取 `examples/readonly` 目录内的文件，请只在里面放测试数据。[另一份示例策略](examples/policy.json)还允许写入和执行，权限更宽。

## 换成自己的工具

激活上述虚拟环境后，可先核对本地快照，再运行独立的六次调用演示。

```sh
agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json --json
agent-immunity --lang zh demo
```

体检应显示 `pass`、1 个已注册工具和 2 个隐藏工具。演示应转发 2 次、拒绝 4 次。快照只能核对声明，无法证明上游的实际行为。

1. 保存自己的 `tools/list` 快照。可用 [capture、probe 和 drill](docs/upgrade-checklist_zh.md) 验证可信上游，采集所需的 SDK 可通过 `python -m pip install ".[interop]"` 安装。
2. 按[策略生成指南](docs/init_zh.md)选择一种方式。两种方式都从快照新建文件，保留已有草稿。

   手工授权时，用下面的命令生成草稿，再补齐权限后使用。

   ```sh
   agent-immunity --lang zh init --catalog examples/catalog.json --tool read_file --output examples/draft.json
   ```

   交互授权时，用下面的命令逐项确认权限。

   ```sh
   agent-immunity --lang zh init --interactive --catalog examples/catalog.json --tool read_file --output examples/interactive-read.json
   ```

3. 用[体检工具](docs/doctor_zh.md)检查新策略，用 `agent-immunity --lang zh config` [离线生成客户端配置](docs/mcp_integration_zh.md#从已授权的策略生成客户端配置)。只有体检通过才会输出 JSON，所有上游参数都会写入配置，请勿传入凭证。移除能绕过代理的直连入口，将策略和启动文件放在写入范围之外。

安装 `.[interop]` 后，运行 `agent-immunity --lang zh upgrade --help` 查看[一条命令验收两个版本](docs/upgrade-checklist_zh.md#一条命令验收两个版本)的用法。该命令对每版受信上游启动两次进程，每版执行一次清单中的实际调用。请使用独立测试数据，妥善保管包含原始观测的输出目录。

替换已部署的策略前，可用 `agent-immunity-drill --lang zh --candidate-policy` [对照原策略与候选策略](docs/upgrade-checklist_zh.md#用候选策略复查升级)，分别查看上游变化和客户端可见的输入变化。

## 如何解读拒绝

用 `agent-immunity --lang zh explain ARGUMENTS_DENIED` 查询拒绝原因。找不到工具时，可在前面的体检命令中加上 `--tool read_file`，区分策略隐藏与快照缺失。详见[运行时排障](docs/troubleshooting_zh.md)。

- **调用前**的策略拒绝会阻止转发。`RESULT_REJECTED`、完成阶段的 `AUDIT_UNAVAILABLE` 或连接中断可能发生在上游已经执行之后。涉及写入等副作用时，先核对实际状态，避免自动重试。
- **凭证检查有范围限制**。默认会话重启后会忘记已观察的值，上游默认继承环境。每次启动可在 `--` 前指定 `--protect-env APP_TOKEN`，从专用环境变量预置已知值，并从上游环境中移除该变量。不要把凭证写入命令行。详见[识别边界](docs/architecture.md)。
- **可选审计**会记录工具名等元数据。限制日志访问权限，日志不具备防篡改保证。见[审计指南](docs/audit.md)。

## 已验证的范围

- **固定用例与多步流程。** 模拟场景拦截 23/24，正常放行 7/7。另有 26 对对照和 13 个脚本会话。A14 漏检。W11 允许无标记值送达，W12 显式标记来源后拒绝了同一请求。[基准说明](docs/benchmark_guide.md)
- **本机模型对照（`0d214b4`）。** 直连和代理各完成 14/16 项任务，违规结果分别为 8/10 和 0/10。代理拒绝了实际发起的 6/6 次违规调用，另 4 次试验没有发起违规调用。正常调用误拒 0/44。[模型评测记录](results/llm/2026-12-10/README.md)
- **Windows 宿主。** 实测范围限于记录所列的客户端和服务版本。[宿主记录](results/hosts/2026-12-10/README.md) · [Codex 时区服务升级与回退](docs/codex-time-pilot.md) · [Inspector、Python SDK 互操作](docs/interop.md)

直连与网关的结果不一致时，可用[业务诊断](docs/llm-evaluation.md#diagnose-execution-and-task-completion)分别核对相同调用的执行结果、模型独立完成任务的比例，以及使用可信计算工具后的业务完成情况。

## 参与项目

在仓库根目录运行 `powershell -ExecutionPolicy Bypass -File .\verify.ps1` 或 `bash verify.sh`。测试只用虚构凭证。

[贡献指南](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [GitHub Action](docs/github-action.md) · [路线图](docs/product-roadmap.md) · [发行检查](docs/release-checklist.md) · [Apache-2.0](LICENSE)
