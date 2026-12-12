<a name="mcp-stdio-接入说明"></a>

# Connect a client over MCP stdio

[简体中文](mcp_integration_zh.md)

The proxy starts and manages one trusted upstream process. It speaks the tools subset of MCP `2025-06-18` over stdio, with one UTF-8 JSON-RPC message per line. Clients discover only tools registered in the local policy. Check the [supported operations](#supported-operations) against the features your client and server use.

The protocol reference covers the [lifecycle](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle), [transports](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) and [tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools).

<a name="启动"></a>

## Start the proxy

From the repository root, activate a Python 3.10+ virtual environment. Install the current checkout, validate the example policy, then start the proxy.

```sh
python -m pip install .
agent-immunity-check --policy examples/policy.json --json
agent-immunity proxy --policy examples/policy.json -- python ../local_tools.py
```

You can also run `python -m agent_immunity.mcp_stdio --policy examples/policy.json -- python ../local_tools.py`. The installed CLI accepts the same arguments with or without the `proxy` subcommand. Both forms require a policy and an upstream command. The sample policies and scripts live in the source checkout. Match their revision to the gateway and check the options when switching builds.

Put all proxy options before `--`. Everything after it is a program and its argument list, passed directly to the upstream process. Its working directory comes from the policy's `workspace`, which is `examples/workspace` in this example. That is why `../local_tools.py` resolves to the sample script. In client configurations, use absolute paths for the gateway, policy, upstream interpreter and script.

<a name="从已授权的策略生成客户端配置"></a>

### Generate a client configuration from an approved policy

Run the command for your platform from the repository root in the virtual environment where you installed the gateway. Each example prints the `command` and `args` for the read-only service. For your own service, supply its policy, catalog snapshot, executable and arguments. See the [policy setup guide](init.md) if you have a catalog but still need to authorize a tool.

**Windows PowerShell**

```powershell
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$server = (Resolve-Path examples/local_tools.py).Path
agent-immunity config --policy examples/readonly.json --catalog examples/catalog.json -- $python -I -X utf8 $server
```

**Linux / macOS**

```sh
agent-immunity config --policy examples/readonly.json --catalog examples/catalog.json -- "$(command -v python)" -I -X utf8 "$PWD/examples/local_tools.py"
```

Paste the JSON into a new stdio server entry in your client. Disable the old entry that connected directly to the upstream, reconnect and inspect the tool list. This example should expose only `read_file`. Reading `hello.txt` should return `Hello from Agent Immunity!`.

- The first argument after `--` must be the absolute path of a local executable. On Windows, choose an `.exe` or `.com` file. To run a script, specify the interpreter first. Subsequent arguments, including script paths, are copied verbatim to the JSON. Relative paths resolve from the policy workspace. Keep credentials out of the arguments. Put `--protect-env NAME` before `--` to protect a named environment variable.
- Configuration generation checks the policy and snapshot offline. It neither starts the upstream, reads protected values nor edits the host configuration. Verify the script path, host environment and actual tool behavior separately. The generated command uses the active Python interpreter in isolated mode, so install the gateway into that environment. Regenerate the entry after moving paths or changing environments.
- Exit `0` produces JSON on stdout. A failed policy check exits `1`. A finding that requires review or a CLI argument error exits `2`. Failures produce no configuration. Run `agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json` for tool and field details. If the catalog is missing, check the current directory and filename. For `SCHEMA_REVIEW`, check the constraints that need manual review in the [policy diagnostics guide](doctor.md).

<a name="环境与重连"></a>

### Environment and reconnection

By default the upstream inherits the proxy's environment, the gateway starts with no preloaded credentials and auditing is off. To protect a known value, have the trusted launcher supply a dedicated variable, then add `--protect-env APP_TOKEN` before `--`. Supply one value per variable, passing only its name on the command line. You can repeat the option with distinct names. Windows treats names case-insensitively. A missing, duplicate or invalid setting stops startup before the proxy launches the upstream.

The gateway checks preloaded values from the first relevant call. It removes the named variables from the upstream's copy of the environment. Other names, including aliases with the same value, still pass through. Limit the host account's permissions and the environment it supplies. The proxy provides no OS sandbox. On reconnection, provide known values again. Credentials learned from earlier tool results belong to the previous session. [Startup protection and rotation](architecture.md#protect-host-known-credentials-at-startup)

<a name="请求与输出超时"></a>

### Request and output timeouts

| Option | Default | What it measures |
| --- | --- | --- |
| `--timeout` | 30 seconds | Time waiting for an upstream reply, starting when the proxy schedules the request for forwarding. Idle time waiting for client input is excluded. |
| `--output-timeout` | 5 seconds | Time allowed for the writer to write and flush one stdout frame. Retries after short writes share the same deadline. |

Both values must be greater than zero and at most 300 seconds. Keep reading stdout. The proxy waits for each frame to finish in order, so other events can be delayed. An output timeout or write failure closes the session. The gateway tries to reap its direct upstream process and exits `1` without sending another error frame. A completed write does not confirm receipt by the client. Neither timeout bounds an entire business operation.

<a name="官方客户端互操作入口"></a>

## Official client interoperability

The [interoperability guide](interop.md) includes setup and end-to-end checks for MCP Inspector 2.14.0's persistent `mcpdo` client and an upstream built with the official Python SDK 1.30.0. Its file and HTTP workflow uses a separate Python 3.12 environment and Node.js 24.22.1. The core gateway still runs on the Python standard library.

If a tool is absent from discovery, this client can return `tool_not_found` itself. The test report distinguishes that outcome from gateway decisions such as `ARGUMENTS_DENIED` and `SENSITIVE_FLOW`. After disconnection, `mcpdo` can reconnect. The test uses a random upstream ID to check session identity. A new proxy session does not inherit credentials learned by the previous session. The separate cancellation check uses the Python SDK's public notification interface. Its result applies to that SDK path. Other clients and hosts need their own tests.

<a name="手工检查协议"></a>

## Check the protocol manually

Start the proxy with the `examples/policy.json` command above and send this initialization request on one line.

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"manual-client","version":"1"}}}
```

Wait for the initialization response, then send the initialized notification.

```json
{"jsonrpc":"2.0","method":"notifications/initialized"}
```

Request the tool list. Wait for its response before sending the file read.

```json
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
```

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"read_file","arguments":{"path":"sample.txt"}}}
```

For the fixed Python version check, use `{"name":"python_version","arguments":{}}` as the call parameters. `write_file` writes to the example workspace. Use a temporary filename and public content for a write check.

Notifications have no response. After receiving the reply to `initialize` and sending `notifications/initialized`, the client can proceed directly to discovery. Sending the entire sequence at once can put requests in the wrong phase.

<a name="支持范围"></a>

## Supported operations

| Operation | Gateway behavior |
| --- | --- |
| `initialize` | Validates the request shape, requests `2025-06-18` from the upstream and requires the upstream's `tools` capability. Returns the negotiated version for the client to check. |
| `notifications/initialized` | Forwards the notification in the expected phase and enters the ready state. There is no notification response. |
| `ping` | Replies locally. Probe the upstream separately to verify its health. |
| `tools/list` | Forwards the optional cursor, exposes the intersection of upstream and locally registered tools, and replaces each tool's `inputSchema` with the policy's parameter definition. |
| `tools/call` | Accepts `name`, `arguments` and optional object-valued `_meta`. Discards request metadata after validation. Supports one in-flight call, with no progress reporting. A pre-dispatch denial prevents forwarding. |
| `notifications/cancelled` | When the ID matches the in-flight request, closes the entire session and terminates the direct upstream. The upstream may terminate before processing the cancellation notice. |
| `notifications/tools/list_changed` | Forwards a notification without extra payload once the session is ready. |
| Tool results | Supports a list of text content blocks and an optional object-valued `structuredContent`. Images, audio, resource links and embedded resources are unsupported. |
| Unsupported features | HTTP/SSE transport, resources, prompts, sampling, elicitation, roots callbacks, batch requests and parallel tool calls. |

Request `_meta` must be an object. Progress tokens and other request metadata stop at the proxy, so clients should not wait for progress notifications. The gateway advertises no client callback capabilities to the upstream and returns a method error for server-initiated requests. It preserves upstream tool descriptions as untrusted data. It makes no guarantee of sanitizing descriptions or detecting prompt injections.

Request IDs must be strings or integers. While another request is in flight, a new request usually receives a busy error. A ping with a different ID can receive a local response. Reusing the in-flight ID closes the session. The proxy keeps no session-wide history of IDs, so clients should assign unique IDs themselves.

<a name="工具调用结果未知"></a>

## When a tool call outcome is unknown

A disconnect, timeout, cancellation or protocol error can end the session after a `tools/call` request enters the upstream send queue and before the proxy obtains a valid result. If the output channel still works, the gateway attempts to return these fields alongside the original request ID and error code.

```json
{"jsonrpc":"2.0","id":4,"error":{"code":-32003,"message":"Upstream communication ended. Check the server process and connection. The tool call outcome is unknown. Check the actual operation status. Do not retry automatically.","data":{"agent_immunity":{"outcome":"unknown","automatic_retry":false}}}}
```

Keep the business operation ID. After reconnecting, use a trusted read-only query to check the actual state. Reuse the result if the operation completed. If you cannot verify it, leave the operation pending confirmation. When the upstream documents an idempotency key, follow that tool's contract to decide whether resubmission is safe. JSON-RPC request IDs correlate replies within the protocol. Cross-session deduplication requires application support.

Policy denials and errors before queuing retain their usual response shape. A disconnected client may never receive an error frame. Absence of the marker gives no assurance that a retry is safe.

<a name="拒绝与异常"></a>

## Refusals and errors

The gateway returns policy denials and protocol errors in English, regardless of the operator's CLI language. For a Chinese explanation, run `agent-immunity --lang zh explain UNKNOWN_TOOL`. A pre-dispatch refusal looks like this.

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

Common pre-dispatch codes include `UNKNOWN_TOOL`, `ARGUMENTS_DENIED`, `TRANSITION_DENIED` and `SENSITIVE_FLOW`. A tool call submitted while another request is in flight normally receives JSON-RPC error `-32000`.

`UNVERIFIED_PAYLOAD` indicates a payload whose decompressed output was truncated during inspection. Both this case and invalid arguments are refused before forwarding. If another piece of text in the same call already matches a credential, the decision is `SENSITIVE_FLOW`. Other incomplete inspections, such as excessive nesting, still yield `ARGUMENTS_DENIED`. When the proxy cannot track a returned result it emits `RESULT_REJECTED` and closes the session.

Upstream tools can return their own errors with `isError: true`. To identify a gateway refusal, check its reserved decision metadata and the call context. An upstream result's `_meta` must be an object. The proxy strips the reserved `agent_immunity` namespace so the upstream cannot impersonate a gateway decision. Other upstream metadata remains untrusted. When a tool result passes validation, its text, including a tool's own error message, retains its original language.

Invalid request parameters, unsupported methods and parse failures produce JSON-RPC errors. Upstream response timeouts, non-JSON output, mismatched response IDs, unsupported result shapes, closed communication channels and over-limit results close the session. An ordinary tool error can leave the session usable and does not advance its successful-call state.

Stdout carries protocol frames only. If the upstream fails to start or communication fails with no request pending, the proxy writes a local diagnostic to stderr. A protocol failure for a pending request is reported in its response. Upstream stderr is drained and discarded to prevent blocking and avoid copying potential credentials into gateway logs. Keep upstream diagnostics or audit records separately if needed. When the client disconnects, the gateway terminates its direct upstream. Descendant processes may survive. [Runtime troubleshooting](troubleshooting.md)

Closing or cancelling a session cannot guarantee rollback. The upstream may already have written a file or sent a request. If an operation's outcome is uncertain, the trusted host should verify its side effects before considering a retry.
