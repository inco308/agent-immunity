# MCP stdio 运行时排障

[English](troubleshooting.md)

**如果写入、发送或执行操作后没有收到明确结果，先查目标文件、接收端或任务记录，暂停自动重试。** 断连、超时、取消和代理拒绝返回结果都不能保证回滚。

## 按错误码查询

在安装了本项目的环境中运行 `agent-immunity --lang zh explain --help` 查看支持的代码。只传错误码，无需提供日志或请求内容。

```sh
agent-immunity --lang zh explain UPSTREAM_NOT_FOUND
agent-immunity --lang zh explain ARGUMENTS_DENIED
agent-immunity --lang zh explain -32001
```

命令只查询本地说明，成功返回 `0`，代码未知或参数数量不对返回 `2`。同一个协议错误码可能涉及多个阶段，请结合当次诊断判断。网关自身的 MCP 拒绝正文和协议错误消息始终使用英文。`--lang zh` 选择本地中文解释，查询不会重试工具调用。

## 连接失败

在安装了项目的虚拟环境中，从仓库根目录运行以下只读示例。第一条只核对本地文件，第二条实际启动示例上游、完成握手并读取样本。

```sh
agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json
python -I examples/quickstart.py --lang zh
```

预期看到 1 个登记工具、2 个隐藏工具和 `Hello from Agent Immunity!`。示例通过后，用自己的策略和完整快照替换第一条命令的两个路径，再逐项检查客户端配置。

| 现象 | 先检查 |
| --- | --- |
| 启动即退出 | 查看代理的标准错误。核对客户端实际使用的解释器、策略和上游程序路径。脚本相对路径从策略的 `workspace` 解析。启用 `--protect-env` 时，确认客户端进程能提供对应变量，勿打印变量值。 |
| `CLIENT_OUTPUT_INIT_FAILED` | 上游尚未启动。检查客户端为代理提供的标准输出管道和可用文件句柄。 |
| `UPSTREAM_NOT_FOUND` | 检查上游程序的绝对路径及工作目录。若程序是解释器，还要单独检查脚本位置。 |
| `UPSTREAM_ACCESS_DENIED` | 核对客户端运行账户对程序的执行权限和对目录的访问权限。 |
| `UPSTREAM_START_FAILED` | 检查程序格式、系统平台和解释器是否匹配。 |
| `-32003` 初始化前通信结束 | 上游已启动但通信提前结束。检查脚本路径、启动参数以及服务是否支持 stdio。 |
| `-32002` 尚未完成初始化 | 等待 `initialize` 成功，再发送 `notifications/initialized` 通知，然后请求 `tools/list`。通知没有响应。 |
| `-32603` 协议或通信错误 | 核对上游是否支持 MCP `2025-06-18` 工具子集。标准输出只能发送每行一条的 UTF-8 JSON-RPC 消息。上游日志应写到标准错误，代理不会转发这些日志。 |

## 工具不可见或调用被拒

用 `--tool` 精确查询一个工具。例如第二条命令应返回 `hidden` 和退出码 `1`，因为示例策略只允许读取。

```sh
agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json --tool read_file
agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json --tool write_file
```

`visible` 只说明两边名称匹配，`missing` 表示快照没有该工具，`unknown` 表示输入无效，无法判断。详见[体检说明](doctor_zh.md)。

- 如果客户端显示 `tool_not_found`，检查是否读完所有 `nextCursor` 分页。代理只列出上游提供且本地策略登记的工具。用[离线体检](doctor_zh.md)核对原始上游快照与策略。`TOOL_MISSING` 表示策略登记的工具在快照中缺失。工具被隐藏时，先确认是否确实需要授权。
- 如果收到 `-32000`，等待前一个请求结束，避免并发提交。每个在途请求使用唯一 ID。
- 如果 `result.isError` 为真，查看 `result._meta.agent_immunity.code`。若同时带有 `result._meta.agent_immunity.decision` 为 `DENY` 的标记，可查询对应的代理决定码。仅有 `isError` 可能是上游业务错误，无法据此判断调用是否已转发。上游工具自己的报错保留原文。

| 调用前拒绝码 | 修复方向 |
| --- | --- |
| `UNKNOWN_TOOL` | 核对工具名、策略路径和当前连接的服务。 |
| `ARGUMENTS_DENIED` | 对照参数类型、必填项、大小、路径范围、网络目标或执行白名单。 |
| `TRANSITION_DENIED` | 核对上一步是否成功，以及策略允许的调用顺序。 |
| `SENSITIVE_FLOW` | 检查是否把凭证带入后续参数，先移除敏感值。 |
| `UNVERIFIED_PAYLOAD` | 代理未能完整检查载荷。改用范围更小、可直接核对的输入。 |

## 上游异常或结果未知

`-32001` 表示上游响应超时，`-32003` 表示上游通信结束，`-32800` 表示请求已取消。若 `error.data.agent_immunity.outcome` 为 `unknown`，工具可能已经执行。客户端断线时可能收不到该字段。详见[工具调用结果未知](mcp_integration_zh.md#工具调用结果未知)。

`RESULT_REJECTED` 发生在上游返回之后。`AUDIT_UNAVAILABLE` 既可能发生在调用前，也可能发生在完成阶段。无法确认阶段时按结果未知处理。先核对实际状态，再排查[审计日志](audit.md)的权限和容量。

提交问题时只提供脱敏后的版本、失败阶段、错误码和最小复现步骤。不要附带完整配置、环境变量、原始参数或工具返回值。更多协议细节见[接入说明](mcp_integration_zh.md)。
