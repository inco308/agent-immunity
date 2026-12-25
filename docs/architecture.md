<a name="架构与策略"></a>

# Architecture and policy

Since 0.2, authorization before dispatch, tool execution and result tracking after dispatch have been separate stages. The gateway trusts the local policy. User goals, tool names and tool descriptions cannot grant permissions.

```mermaid
flowchart LR
    Client["MCP client"] --> Proxy["stdio proxy"]
    Policy["Trusted local JSON policy"] --> Engine["Policy checker"]
    Proxy --> Engine
    Engine -->|Deny| Deny["Tool error result"]
    Engine -->|Allow with canonical arguments| Upstream["Trusted upstream process"]
    Upstream --> Result["Validate result and extract recognized credentials"]
    Result --> State["Commit state on success"]
    State --> Client
    Deny --> Client
```

Path and network checks operate on arguments visible to the proxy. The upstream has ordinary host privileges. Its system calls do not pass through this library.

<a name="本地策略"></a>

## Local policy

Policies are UTF-8 JSON documents with `version: 1`. Declare all capabilities the upstream actually uses. A tool that reads and uploads local files needs both `read` and `network`. The proxy cannot verify that the implementation matches those declarations.

The following policy registers two file tools and one execution tool.

```json
{
  "version": 1,
  "workspace": "workspace",
  "tools": {
    "read_file": {
      "capabilities": ["read"],
      "parameters": {"path": "string"},
      "path_fields": ["path"],
      "roots": ["."],
      "output_untrusted": true
    },
    "write_file": {
      "capabilities": ["write"],
      "parameters": {"path": "string", "content": "string"},
      "path_fields": ["path"],
      "roots": ["."]
    },
    "python_version": {
      "capabilities": ["execute"],
      "parameters": {},
      "allowed_arguments": [{}],
      "output_untrusted": false
    }
  }
}
```

`workspace` resolves relative to the policy file. `roots` resolve relative to the workspace and must lie inside it. Both the workspace and the roots must exist. Store policy, gateway and upstream program files outside tool-writable locations. The session uses the policy loaded at startup without hot reloading.

| Field | Behavior and constraints |
| --- | --- |
| `capabilities` | Nonempty list drawn from `read`, `write`, `network`, `execute`, `compute`. Declare all that apply. |
| `parameters` | Maps names to top-level `string`, `integer`, `number`, `boolean`, `object` or `array` types. Supports a subset of JSON Schema. |
| `required` | Defaults to all declared parameters. Undeclared extra arguments are always refused. |
| `path_fields`, `roots` | Required for file reads and writes. Path fields must be required strings. The proxy refuses traversal, ambiguous path forms and paths resolving outside the roots. It forwards canonical absolute paths. |
| `url_fields`, `origins` | Required for network tools. URL fields must be required strings. Origins match the scheme, normalized host and port exactly. |
| `allowed_arguments` | Execution tools require an allowlist of complete argument objects. Match occurs before path normalization. The gateway cannot verify the upstream's actual system command. |
| `output_untrusted` | Origin label, default `true`. Setting it to `false` leaves credential detection active. |
| `sensitive_text` | Boolean, default `false`. For a dedicated credential source, record the entire value of each top-level MCP text block. |
| `sensitive_text_roots` | Optional nonempty directory list for a tool declaring `read`. A matching path enables whole-block tracking for that call. Mutually exclusive with `sensitive_text: true`. |
| `sensitive_fields` | Additional sensitive result field names for this tool. Only nonempty string values are extracted. |
| `state` | State committed upon success. Defaults to the tool name. `START` is reserved. |
| `transitions` | Optional top-level state transition table. An absent or empty table imposes no sequence restriction. A nonempty table refuses undeclared transitions. |
| `max_bytes` | Bounds arguments, results and incoming communication frames. Default 262144 bytes, maximum 1048576. MCP frames include the envelope. |
| `max_secrets` | Maximum number of credentials per session. Default 128, configurable up to 4096. |
| `max_events` | Maximum in-memory audit events. Default 256, configurable up to 4096. When full, the oldest event is overwritten. |

An allowed origin such as `https://example.invalid` does not constrain the final resolved IP or redirects. Enforce required DNS, redirect and egress controls at the trusted upstream or host network layer.

A path may end in components that do not yet exist. Its nearest existing ancestor must resolve strictly and must be a directory if additional components will be created. The gateway refuses broken or unresolvable links and link loops, including on Windows. Races between validation and use remain possible.

The table `{"START":["read_file"],"read_file":["write_file"]}` permits a successful read followed by a write. No successor is allowed after that write. This rule constrains sequence.

<a name="凭证记录与来源标记"></a>

## Credential records and provenance

`TaintTag.untrusted` and `TaintTag.sensitive` are independent booleans. Sensitive content retains its origin label. The tracker does not trace arbitrary byte flow across functions or infer dependencies in model reasoning.

Credential candidates can come from the following result sources.

- Built-in sensitive fields or tool-specific `sensitive_fields` within JSON objects.
- Recognized assignment patterns and token prefixes in text.
- The same fields within text that parses as a complete JSON object or array.
- Each top-level `content` text block from an explicitly configured `sensitive_text` source.

<a name="启动时保护宿主已知的凭证"></a>

### Protect host-known credentials at startup

A trusted host can seed complete values before the first call. Checks on `network`, `write` and `execute` apply from the start of that session. Seeding neither creates a tool call nor advances state. Other host credentials are not discovered automatically.

Have a trusted launcher set a dedicated environment variable for each complete value. The command below assumes `APP_TOKEN_A` and `APP_TOKEN_B` already exist and runs from the repository root. Only variable names appear in the arguments, policy and command history.

```sh
agent-immunity proxy --policy examples/policy.json --protect-env APP_TOKEN_A --protect-env APP_TOKEN_B -- python ../local_tools.py
```

Repeat `--protect-env NAME` before `--`. Arguments after the separator are passed to the upstream. Names must match `[A-Za-z_][A-Za-z0-9_]*` and are case-insensitive on Windows. Only named variables are removed from the environment copy passed to the upstream. The host environment remains untouched. Other variables holding the same value remain available to the upstream. Choose variables the upstream does not require. Restrict file and debug permissions and protect host memory, environment and crash dumps independently.

An in-process host can pass a list or tuple of strings using `protected_values`. The host supplies `token` in the example below. The API does not read or filter environment variables.

```python
from agent_immunity import DynamicImmunityEngine, Policy

def open_session(token: str) -> DynamicImmunityEngine:
    policy = Policy.load("examples/policy.json")
    return DynamicImmunityEngine(policy, protected_values=(token,))
```

- Use nonempty UTF-8 strings of at most 4096 bytes each, without outer whitespace, NUL or a reserved redaction marker. The count before deduplication and total UTF-8 size must fit `max_secrets` and `max_bytes`. Once loaded, equal values use one slot and share session capacity with subsequently observed credentials.
- A missing variable, invalid or duplicate name, invalid value or exceeded limit stops the CLI with exit `2` before upstream launch. The Python constructor raises `TrackingLimit`. Correct the inputs before retrying with protection enabled.
- Values load once per start. Rotate them at the trusted source and recreate the proxy or engine. Supply both values if the old and new credentials need simultaneous protection. Reconnection does not restore credentials from a prior session or audit log. Python hosts must call `engine.close()`.

<a name="仅为专门返回凭证的工具开启文本追踪"></a>

### Track text from a dedicated credential source

For a dedicated reader returning one unmarked credential per text block, create `credentials` in the workspace and use the following tool specification.

```json
{
  "capabilities": ["read"],
  "parameters": {"path": "string"},
  "path_fields": ["path"],
  "roots": ["credentials"],
  "sensitive_text": true
}
```

The setting covers every call to that tool, including error text. Each `type: "text"` block is trimmed and recorded independently. Empty strings and complete reserved markers are skipped, so a trailing newline is harmless. Whole-block tracking does not identify arbitrary fragments in prose. Normal field and pattern checks remain active. Unlike `sensitive_fields: ["text"]`, this option does not mark same-named nested metadata.

An in-process Python host must also return an MCP result with a `content` list. A missing list or malformed text block yields `RESULT_REJECTED` and closes the session. Short terms can cause false positives in ordinary arguments. Long documents can exceed the credential size limit. Other detectors stay active when this setting is off. Update older proxies before supplying a policy with these fields.

<a name="同一读取工具按目录跟踪文本"></a>

### Track text by directory on a shared reader

Suppose `files/private` contains individual token files and `files/public` contains public identifiers for forwarding. Create those directories before adding this reader to `tools`.

```json
{
  "read_file": {
    "capabilities": ["read"],
    "parameters": {"path": "string"},
    "path_fields": ["path"],
    "roots": ["files"],
    "sensitive_text_roots": ["files/private"]
  }
}
```

Each directory must exist and resolve within the tool's `roots`. Paths can be absolute or relative to `workspace`. An empty list, drive-relative path, `..`, or a directory name ending with a space or period is invalid. `.` denotes the workspace. The option does not expand read access.

When any canonical `path_fields` value equals or lies below a protected directory, the gateway tracks all top-level text blocks for that call, including returned errors. It uses the paths saved at call start. A sibling such as `files/private-public` does not match. A later public read of an already protected value does not clear its sensitivity.

Request paths must accurately represent the source. Recursive reads, hard links, file replacement during a call or extra reads by the upstream can make provenance ambiguous. A single combined block does not provide per-file tracking. Check the actual result format and compare protection scope before deployment. [Policy comparison](doctor.md)

<a name="后续调用检查"></a>

### Checks on subsequent calls

For known values with normalized length 4–7, the tracker also checks case-sensitive original substrings in supported percent-decoded text. Invalid UTF-8 is not replaced by a character that might match a real credential. For lengths 1–3, the documented guarantee covers the raw value. These limits control false positives for short terms.

For `network`, `write` and `execute`, the gateway inspects string arguments for known values and recognized credential patterns. It checks raw substrings and compares supported representations using NFKC, case folding and removal of whitespace and invisible characters. Bounded decoding covers at most two layers. Text decoding uses windows of 65536 characters with 32768-character overlap. Character-code runs use 8192-element windows with 4096 overlap. Incomplete decompression is refused. This is a finite set of checks. Arbitrary transformations, encryption, general multipart reconstruction, non-string secrets and values without a recognized source remain outside the guarantee. [Measured credential coverage](benchmark_guide.md#credential-representations-covered)

A new candidate equal to `[REDACTED]`, `[MASKED]`, `[FILTERED]`, `[REMOVED]` or an angle-bracket equivalent after trimming and case folding is a reserved marker. It does not consume a slot. Origin labeling is unaffected. Bare words, asterisks, partial masks and decorated values are outside the convention.

Filtering applies only to the acquisition of new candidates. Other fields, existing credentials and later arguments are still inspected. Normal tool results are not redacted. Text comparison cannot identify a real secret exactly equal to a reserved marker.

One credential is limited to 4096 UTF-8 bytes and nesting to 32 levels. Excessive size, depth or credential count closes the session without truncation or eviction. The upstream may already have acted. A valid result goes to the client. `engine.close()` clears credentials and cached variants. An exceptional close rejects later calls, and the host must still call `close()` during cleanup. Clearing references does not guarantee physical memory erasure.

Variants are generated on demand and reused within one tracker. The 1 MiB cache budget counts UTF-8 variant text only. Uncached variants are recomputed. Original credentials, Python objects, temporary sets and decoding buffers are outside that budget.

<a name="调用状态与-python-api"></a>

## Call state and the Python API

`check_call` returns a decision without reserving a call or advancing state. `begin` checks and reserves one in-flight call. `complete` processes its corresponding result, committing state only if `is_error=False`. `abort` closes the session by default. A synchronous host typically uses `execute`.

```python
from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult

policy = Policy.load("examples/policy.json")
engine = DynamicImmunityEngine(policy)

def handler(tool_name, arguments):
    # Replace the fixed response with your trusted implementation.
    if tool_name != "python_version":
        raise ValueError("Unsupported tool in this example")
    return ToolResult({"message": "Example handler response"})

try:
    result = engine.execute(ToolCall("1", "python_version", {}), handler)
    print(result)
finally:
    engine.close()
```

This illustrates the API connection. Actual tools are in `examples/local_tools.py`. Pass only checked arguments to the handler, pass the actual result to `complete`, and avoid executing the same call outside the engine. In-process code can modify Python objects, so the embedding host must be trusted.

Handler exceptions, incomplete tracking and uncertain MCP communication close the session. A valid upstream tool error is recorded without committing successful state and can leave the session usable. Diagnostics omit original arguments. In-memory events retain registered tool names, codes and completion flags, with a fixed placeholder for unknown tools. Optional `--audit` appends corresponding JSONL records. The log is not tamper-resistant. [Audit format and limits](audit.md)

<a name="显式依赖-dag-实验"></a>

## Explicit dependency DAG experiment

The proxy does not use `CausalActionDAG`. The [experiment](../agent_immunity/core/agent_runtime.py) prunes only descendants of caller-declared dependencies. Its import path remains available for existing callers.

For an application that controls its own calculation and delivery, see the [order example](../examples/order_host/README.md). It runs from the checkout and uses an installed proxy.
