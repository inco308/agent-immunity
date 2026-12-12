<a name="mcp-stdio-运行时排障"></a>

# Troubleshoot an MCP stdio connection

[简体中文](troubleshooting_zh.md)

**If a write, send or execution attempt has no confirmed result, pause automatic retries.** Check the destination file, receiver or job record first. A disconnect, timeout, cancellation or rejected upstream result can leave the operation's side effects in place.

<a name="按错误码查询"></a>

## Look up an error code

In the environment where you installed the gateway, run `agent-immunity explain --help` for the supported codes. This lookup needs only the code. Keep logs and request contents out of the command.

```sh
agent-immunity explain UPSTREAM_NOT_FOUND
agent-immunity explain ARGUMENTS_DENIED
agent-immunity explain -32001
```

The command reads local explanations. It exits `0` for a known code and `2` for an unknown code or the wrong number of arguments. A protocol error code can refer to more than one stage, so read the diagnostic for the particular call. Gateway-generated MCP refusals and protocol errors use fixed English text. For a Chinese explanation on your terminal, run `agent-immunity --lang zh explain ARGUMENTS_DENIED`. The lookup does not repeat the tool call.

<a name="连接失败"></a>

## Diagnose a connection failure

From the repository root, use the virtual environment where you installed the project. The first command checks local files. The second starts the example upstream, completes a real handshake and reads a sample file.

```sh
agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json
python -I examples/quickstart.py
```

Expect one registered tool, two hidden tools and `Hello from Agent Immunity!`. Once the example works, supply your own policy and complete catalog snapshot to the first command. Then check each path in the client entry.

| Symptom | What to check |
| --- | --- |
| Proxy exits at startup | Read the proxy's stderr. Check the interpreter, policy and upstream executable paths the client actually uses. A relative script path resolves from the policy's `workspace`. With `--protect-env`, check that the client process can supply the named variable without printing its value. |
| `CLIENT_OUTPUT_INIT_FAILED` | The upstream has not started. Check the client's stdout pipe for the proxy and the available file handles. |
| `UPSTREAM_NOT_FOUND` | Check the upstream executable's absolute path and working directory. If you launch an interpreter, check the script path separately. |
| `UPSTREAM_ACCESS_DENIED` | Check the client account's permission to execute the program and access the directory. |
| `UPSTREAM_START_FAILED` | Check that the executable format, platform and interpreter match. |
| `-32003` before initialization | The upstream started, but communication ended early. Check the script path, launch arguments and stdio support. |
| `-32002` during initialization | Wait for a successful `initialize` reply, then send `notifications/initialized` before requesting `tools/list`. The notification has no response. |
| `-32603` protocol or communication error | Verify support for the tools subset of MCP `2025-06-18`. Stdout must contain only UTF-8 JSON-RPC messages, one per line. Upstream logs belong on stderr. The proxy discards upstream stderr. |

<a name="工具不可见或调用被拒"></a>

## Look up a missing tool or a refused call

Use `--tool` with an exact name. In this example the read-only policy registers `read_file`. The second command should report `hidden` and exit `1` for `write_file`.

```sh
agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json --tool read_file
agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json --tool write_file
```

`visible` means the name appears in both the catalog and the policy. `missing` means the catalog does not list the tool. `unknown` means the inputs did not allow a determination. [Policy diagnostics](doctor.md)

- If the client reports `tool_not_found`, check that it has followed every `nextCursor` page. The proxy lists a tool only when the upstream offers it and the policy registers it. Compare the complete original upstream catalog with the policy. `TOOL_MISSING` means the policy registers a tool missing from the snapshot. For a hidden tool, confirm the intended access before granting it.
- For `-32000`, wait for the in-flight request to finish before sending another. Give each in-flight request a unique ID.
- For `result.isError: true`, inspect `result._meta.agent_immunity.decision` and `result._meta.agent_immunity.code`. The `DENY` marker identifies a gateway decision you can look up locally. An upstream tool can set `isError` on its own business error. That flag alone cannot tell you whether the call was forwarded. Upstream tool messages retain their original text.

| Pre-dispatch denial | What to check |
| --- | --- |
| `UNKNOWN_TOOL` | Verify the tool name, policy path and server on the current connection. |
| `ARGUMENTS_DENIED` | Check required arguments, types and size, then review path roots, network destinations or the execution argument allowlist. |
| `TRANSITION_DENIED` | Check whether the previous call succeeded and whether the policy allows this call next. |
| `SENSITIVE_FLOW` | Look for a credential carried into a later argument. Remove the sensitive value before resubmitting. |
| `UNVERIFIED_PAYLOAD` | The proxy could not inspect the entire payload. Use a smaller input whose contents can be verified directly. |

<a name="上游异常或结果未知"></a>

## Handle an upstream failure or unknown outcome

`-32001` means the upstream response timed out, `-32003` means upstream communication ended, and `-32800` means the request was cancelled. When `error.data.agent_immunity.outcome` is `unknown`, the tool may already have acted. A client that loses its connection might never receive that field. [Unknown tool outcomes](mcp_integration.md#when-a-tool-call-outcome-is-unknown)

`RESULT_REJECTED` occurs after the upstream has returned a result. `AUDIT_UNAVAILABLE` can occur before dispatch or while recording completion. If the stage is unclear, treat the outcome as unknown. Check the actual application state, then inspect the permissions and available space for the [audit log](audit.md).

When filing an issue, include the versions, failure stage, error code and minimal reproduction steps. Redact sensitive data. Omit full configurations, environment variables, raw arguments and tool outputs. [MCP stdio setup and protocol details](mcp_integration.md)
