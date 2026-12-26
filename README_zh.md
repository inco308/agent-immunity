# Agent Immunity

[English](README.md) · [接入指南](docs/mcp_integration_zh.md) · [威胁模型](docs/architecture.md) · [变更记录](CHANGELOG.md)

Agent Immunity 在本地 MCP 客户端和工具进程之间检查调用。你可以只开放 `read_file`，把读取范围限制在一个目录。升级工具服务前，还可以用同一组调用比较两个版本的权限与返回结果。

**0.3.0 开发预览** · Python 3.10+ 标准库 · MCP `2025-06-18` stdio 工具子集。策略默认拒绝未授权调用。请只接入可信上游，代理无法隔离进程或阻止它自行访问系统。

## 跑通第一次读取

已安装时可直接运行 `agent-immunity --lang zh demo`，观察两次转发和四次拒绝。[安装包核验](docs/doctor_zh.md#安装与获取发行包)

以下示例需要源码中的 `examples/`。在仓库根目录执行，无需模型或客户端。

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

第三条命令只应发现 `read_file`，并输出 `PASS  read_file(hello.txt) -> Hello from Agent Immunity!`。最后一条命令打印 JSON。复制 `command` 与 `args` 到客户端的新 stdio 条目，重连后读取 [hello.txt](examples/readonly/hello.txt)。移动目录后请重新生成配置。

## 换成自己的工具

1. 保存可信上游的 `tools/list` 快照。[按工具授权](docs/init_zh.md)，从[只读策略](examples/readonly.json)开始。策略和启动文件要放在工具可写目录之外。
2. 用 [agent-immunity-check](docs/doctor_zh.md) 核对快照。通过后用 `agent-immunity --lang zh config` [生成客户端配置](docs/mcp_integration_zh.md)。参数会写入配置，请勿传入凭证。移除绕过代理的直连条目。

## 升级前检查

只比较两份策略时，激活虚拟环境，在仓库根目录运行以下命令。无需连接上游。

```sh
agent-immunity-check --lang zh --baseline examples/readonly.json --policy examples/policy.json --json
```

预期为 `review`（退出码 2）。第二份策略新增了 `write_file` 和 `python_version`，并允许读取原目录之外的文件。

上游的工具列表没变，返回值也可能变。比如[时区服务升级](docs/upgrade-checklist_zh.md)后，返回值多了两个星期字段。要比较实际调用，先运行 `python -m pip install ".[interop]"`，再用 `agent-immunity --lang zh upgrade`。新旧服务各启动两次，各执行一遍调用清单。请用一次性数据，妥善保管报告。

## 如何解读拒绝

- `agent-immunity --lang zh explain ARGUMENTS_DENIED` 可查询原因。转发前拒绝不会触达上游。遇到 `RESULT_REJECTED`、完成阶段的 `AUDIT_UNAVAILABLE` 或断线，先核实写入或交付结果再决定是否重试。
- 会话重启后默认不保留已知凭证。可用 `--protect-env APP_TOKEN` 预置专用变量并从上游环境移除。见[凭证边界](docs/architecture.md)和[审计日志权限](docs/audit.md)。

## 已验证的范围

固定用例中拦截 23/24，正常放行 7/7。A14 漏检，W11 中未标记的值可以送达。[用例与局限](docs/benchmark_guide.md) · [排障](docs/troubleshooting_zh.md)

## 参与项目

在仓库根目录运行 `powershell -ExecutionPolicy Bypass -File .\verify.ps1` 或 `bash verify.sh`。测试只用虚构凭证。

[贡献指南](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [GitHub Action](docs/github-action.md) · [Apache-2.0](LICENSE)
