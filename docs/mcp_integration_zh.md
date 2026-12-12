# MCP stdio 接入说明

[English](mcp_integration.md)

当前代理实现固定 MCP `2025-06-18` 的工具子集，使用一行一个 UTF-8 JSON-RPC 消息的 stdio 通信。它启动并管理一个真实上游进程，向客户端只公开本地策略登记的工具。它并非完整、透明的 MCP 实现，不能据此宣称兼容任意客户端或上游。

协议参考：[生命周期](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle)、[传输](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)、[工具](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)。下面列出的范围以本仓库代码为准。

## 启动

在仓库根目录激活 Python 3.10+ 虚拟环境，再从当前工作树安装并检查示例策略。以下命令通过 `--lang zh` 选择中文终端提示。网关自身的 MCP 拒绝正文和协议错误消息始终使用英文。

```sh
python -m pip install .
agent-immunity-check --lang zh --policy examples/policy.json --json
agent-immunity --lang zh proxy --policy examples/policy.json -- python ../local_tools.py
```

直接运行当前源码可用 `python -m agent_immunity.mcp_stdio --lang zh --policy examples/policy.json -- python ../local_tools.py`。安装后的 CLI 允许省略 `proxy`。必须显式提供 `--policy` 和上游命令。示例策略和上游脚本随仓库提供，换用其他工作树、远端主线或发行包时须分别确认版本及选项。

代理选项全部放在 `--` 之前。后面是受信上游的程序及参数，代理不经 shell 解析。上游工作目录来自策略的 `workspace`，示例中为 `examples/workspace`，所以 `../local_tools.py` 指向示例脚本。部署到客户端时建议为代理、策略、上游解释器和脚本分别指定绝对路径。

### 从已授权的策略生成客户端配置

激活安装了本项目的虚拟环境，在仓库根目录运行下面任意一组命令。示例生成只读服务的 `command` 和 `args`。接入自己的服务时，替换策略、快照、上游程序及其参数。若只有快照，可先按[授权指南](init_zh.md)生成策略。

**Windows PowerShell**

```powershell
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$server = (Resolve-Path examples/local_tools.py).Path
agent-immunity --lang zh config --policy examples/readonly.json --catalog examples/catalog.json -- $python -I -X utf8 $server
```

**Linux / macOS**

```sh
agent-immunity --lang zh config --policy examples/readonly.json --catalog examples/catalog.json -- "$(command -v python)" -I -X utf8 "$PWD/examples/local_tools.py"
```

把 JSON 放进客户端的一个新 stdio 服务条目，停用原来直连上游的条目，重连后核对工具列表。上例应只显示 `read_file`，读取 `hello.txt` 应得到 `Hello from Agent Immunity!`。

- `--` 之后第一个参数必须是本机可执行文件的绝对路径。Windows 下请选择 `.exe` 或 `.com`，运行脚本时先指定解释器。脚本路径等后续参数会原样写入 JSON，相对路径以策略的 `workspace` 为准。不要传入明文凭证。需要保护的变量名用 `--protect-env NAME` 放在分隔符之前。
- 此命令不启动上游、不读取保护变量的值，也不修改宿主配置。它检查本地声明与快照，无法确认上游实际行为、脚本是否存在或宿主环境是否齐全。代理使用当前解释器的隔离模式，须在同一环境安装项目。环境或目录改变后请重新生成。
- 成功时退出码为 `0`，标准输出只有 JSON。体检错误返回 `1`，需人工审阅或参数错误返回 `2`。失败时不输出配置。用 `agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json` 定位工具和字段。若提示快照文件不存在，先检查当前目录与文件名。若提示 `SCHEMA_REVIEW`，请对照[体检说明](doctor_zh.md)核实未覆盖的约束。

### 环境与重连

默认情况下，上游继承代理进程的环境，启动时没有预置凭证，也不写审计文件。需要保护已知值时，由受信启动器提供专用环境变量，在上例的 `--` 前添加 `--protect-env APP_TOKEN`。每个变量只保存一个值，命令行只写名称。可重复指定不同名称，Windows 上名称不区分大小写。缺失、重复或无效的配置会让代理在启动上游前退出。

代理从第一次相关调用起检查预置值，只从上游环境副本移除指定名称。同值的别名和其他变量仍会传给上游。请限制宿主账户权限和传入环境，代理不提供操作系统隔离。重连时须重新提供已知值，旧会话从工具结果中学到的凭证不会自动恢复。详见[启动保护与轮换](architecture.md#protect-host-known-credentials-at-startup)。

### 请求与输出超时

| 选项 | 默认值 | 计时范围 |
| --- | --- | --- |
| `--timeout` | 30 秒 | 从代理安排转发请求起等待上游响应，空闲等待客户端输入时不计时 |
| `--output-timeout` | 5 秒 | 代理等待写线程完成单帧 stdout 写入和刷新，短写重试共用同一期限 |

两项均须大于 0 且不超过 300 秒。客户端应持续读取 stdout。代理按顺序等待每一帧写完，等待期间其他事件的处理可能延后。输出超时或写入失败时，代理关闭会话、尝试回收直接上游并以状态码 1 退出，不再补发错误帧。写入完成不保证客户端已收到消息。这两个时限都不能用作整次调用的端到端时限。

## 官方客户端互操作入口

[互操作指南](interop.md)提供 MCP Inspector 2.14.0 的 `mcpdo` 持久连接客户端及官方 Python SDK 1.30.0 上游，包含可复制的配置、安装命令、完整文件/HTTP 业务链和端到端断言。它使用独立的 Python 3.12 测试环境与 Node 24.22.1；核心代理的标准库依赖范围不变。

该客户端在工具发现中看不到未登记工具时，会自行返回 `tool_not_found`；端到端报告将这种客户端拒绝与代理的 `ARGUMENTS_DENIED`、`SENSITIVE_FLOW` 区分。mcpdo 在连接断开后可以重新连接，但新代理会话不继承旧凭证记录；会话连续性通过上游随机 ID 核对。取消补充验证使用 Python SDK 的公开通知接口，不将其归为 Inspector 的取消能力，也不扩展为其他宿主的兼容性声明。

## 手工检查协议

终端启动后，先发送一行初始化请求：

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"manual-client","version":"1"}}}
```

等到收到初始化响应，再发送初始化完成通知：

```json
{"jsonrpc":"2.0","method":"notifications/initialized"}
```

随后可发送工具发现请求，收到响应后再调用工具：

```json
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
```

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"read_file","arguments":{"path":"sample.txt"}}}
```

固定版本查询使用 `{"name":"python_version","arguments":{}}`。调用 `write_file` 会实际写入示例工作区，请只提供临时文件名和公开内容。

通知不产生响应，因此不要在发送 `notifications/initialized` 后等待一个通知响应。需要等待的是先前的初始化请求。客户端应按响应进行握手，而不是一次性无序发送整套消息。

## 支持范围

| 操作 | 当前行为 |
| --- | --- |
| `initialize` | 校验必要形状；向上游固定请求 2025-06-18，要求上游提供 tools 能力；向客户端返回该版本供其判断兼容性 |
| `notifications/initialized` | 在正确阶段转发，进入就绪状态；不响应通知 |
| `ping` | 由代理本地回复，不能用它证明上游健康 |
| `tools/list` | 转发可选 cursor，仅返回上游列出且本地登记的工具；以本地参数定义替换 inputSchema |
| `tools/call` | 接受 name、arguments 和可选对象类型 _meta；_meta 校验后丢弃，不支持进度输出；单个在途调用；拒绝决定不转发上游 |
| `notifications/cancelled` | ID 匹配在途请求时关闭整个会话并终止直接上游；不保证取消通知先于终止被上游处理 |
| `notifications/tools/list_changed` | 就绪后转发不含额外载荷的通知 |
| 工具结果 | 支持 text 内容列表及可选对象类型 structuredContent；不支持图片、音频、资源链接或嵌入资源 |
| 其他能力 | 不代理 HTTP/SSE、resources、prompts、sampling、elicitation、roots 回调、批量请求或并行工具调用 |

请求参数中的 `_meta` 仅接受对象，校验后丢弃，不向上游传递进度令牌等内容；客户端不应等待进度通知。代理不向上游宣告客户端回调能力；收到服务端请求时返回方法不支持。工具描述可以从上游保留，因此它仍应当作不可信输入处理。当前没有描述清洗或提示注入文本检测保证。

请求 ID 仅允许字符串或整数。在途时新请求通常返回忙；不同 ID 的 ping 可本地响应。与在途请求重复的 ID 会终止会话。当前代理不维护跨整个会话的历史 ID 集合，客户端仍应自行使用唯一 ID。

## 工具调用结果未知

`tools/call` 已进入上游发送队列、代理尚未取得有效工具结果时，如果会话因断线、超时、取消或协议错误终止，代理会在输出通道仍可用时尝试在原请求 ID 和原错误码旁添加以下字段。

```json
{"jsonrpc":"2.0","id":4,"error":{"code":-32003,"message":"Upstream communication ended. Check the server process and connection. The tool call outcome is unknown. Check the actual operation status. Do not retry automatically.","data":{"agent_immunity":{"outcome":"unknown","automatic_retry":false}}}}
```

遇到该标记，应保留业务操作编号，重新连接后先通过受信的只读查询核对实际状态。查到已完成就复用其结果，无法核实时将操作保留为待确认。上游若提供有文档的幂等键，可依照该工具的契约决定是否再次提交。JSON-RPC 请求 ID 只用于关联协议响应，跨会话去重需要业务方支持。

权限拒绝和入队前的错误沿用已有响应。客户端自身断线时可能连错误消息也收不到，因此缺少该标记同样不能作为安全重试的依据。

## 拒绝与异常

网关以英文返回策略拒绝和协议错误。策略拒绝的工具结果带有 `isError: true` 和决定码。需要中文说明时，可运行 `agent-immunity --lang zh explain UNKNOWN_TOOL`。下例是一项调用前拒绝。

```json
{
  "jsonrpc": "2.0",
  "id": 4,
  "result": {
    "content": [{"type": "text", "text": "Tool not registered in the local policy. The call was not forwarded."}],
    "isError": true,
    "_meta": {
      "agent_immunity": {
        "decision": "DENY",
        "code": "UNKNOWN_TOOL"
      }
    }
  }
}
```

常见调用前拒绝码包括 `UNKNOWN_TOOL`、`ARGUMENTS_DENIED`、`TRANSITION_DENIED` 和 `SENSITIVE_FLOW`。客户端在已有请求在途时又发起工具调用，通常收到 JSON-RPC 错误 `-32000`。载荷超出可完整验证的范围（解压输出被截断）时返回 `UNVERIFIED_PAYLOAD`：它与 `ARGUMENTS_DENIED` 的区别是"没检查完"而不是"参数不合法"，两者都拒绝该调用且都不转发；同一调用里另一段文本已确认含凭证时仍返回 `SENSITIVE_FLOW`，嵌套过深等其他没检查完的情形仍返回 `ARGUMENTS_DENIED`。结果无法跟踪时返回 `RESULT_REJECTED` 并关闭会话。仅看 `isError` 无法区分上游工具错误与代理拒绝，应结合代理保留元数据和调用上下文处理。上游结果的 `_meta` 必须是对象，其中 `agent_immunity` 命名空间会被移除，防止上游冒充代理决定；其他上游元数据仍按不可信数据处理。通过校验的上游工具正文（含上游自己的业务报错）保留原文。

无效参数、未支持方法、解析失败等使用 JSON-RPC 错误。上游响应超时、非 JSON 输出、错误响应 ID、结果形状不支持、通信结束或结果超限会关闭会话。正常工具错误可以继续会话，但不会更新成功状态。

stdout 只传输协议消息。代理启动上游失败或无在途请求时通信异常，会在标准错误给出本地提示。已有请求的协议失败通过对应响应报告。见[运行时排障](troubleshooting_zh.md)。上游 stderr 被持续读取并丢弃，避免阻塞及把潜在凭证写进代理日志；因此它不是上游调试日志或审计存档。客户端断开时代理终止直接上游进程；不能由此推断所有子孙进程都已停止。

任何关闭或取消都不保证回滚：上游可能已经写文件或发出请求。发生结果不确定时，应由受信宿主核查真实副作用，不能盲目自动重试有副作用的调用。
