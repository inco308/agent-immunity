<a name="从-01-迁移到-02"></a>

# Migrate from 0.1 to 0.2

Version 0.2 introduced a breaking experimental redesign around explicit authorization, actual tool calls and verifiable observations. Existing integrations need to reconnect using the new interfaces.

| 0.1 interface or behavior | Change in 0.2 |
| --- | --- |
| Permissions inferred from a user goal or tool name | A local JSON policy grants permissions. `user_goal` cannot grant them. |
| Simulated registry and predefined calls | Use a trusted host handler or a real MCP upstream. |
| Mutually exclusive taint categories | `TaintTag.untrusted` and `sensitive` are independent. Credential recognition covers a bounded set of representations. |
| State advances during call inspection | Pair `begin` with `complete`. Only a successful tool result commits the transition. |
| `AgentRuntime` and the scripted self-healing flow | Removed. The explicit `CausalActionDAG` remains a separate experiment. |
| MCP demo script run without arguments | Use the new proxy entry point and supply a policy and an upstream command. |
| SSE and transparent compatibility claims | The supported interface is the MCP `2025-06-18` stdio tools subset. |
| Simulated kernel events, synthetic PCAP and mock LLM baselines | Independent-process tests and the public rule benchmark replace these in the verification path. |

<a name="迁移步骤"></a>

## Migration steps

1. Review the upstream implementation. Register every capability and argument channel for each tool. Execution requires an exact argument allowlist controlled by the trusted host.
2. Prepare a separate workspace. Keep the policy, gateway and upstream scripts outside tool-writable directories. Review file paths, network origins, result sizes and call order against the intended task.
3. For Python embedding, construct a `Policy` and pass it to `DynamicImmunityEngine`. Use `execute` around a trusted handler. Asynchronous hosts must pair `begin` and `complete` and call `abort` if the operation fails.
4. For MCP, complete initialization before calling `tools/list` or `tools/call`. Issue calls serially. Verify that the client handles supported text and structured results and closes the session after cancellation.
5. Use `isError`, reserved gateway decision metadata and JSON-RPC errors to distinguish tool errors, policy refusals and uncertain outcomes. A timeout or cancellation may follow a side effect. Check the operation before retrying.
6. Run `verify.ps1` and add ordinary business calls, permission checks and cases covering known limitations. Use the actual results to define the deployment scope.

<a name="对外描述同步"></a>

## Update public descriptions

Retire earlier claims of “100% protection”, “zero false positives”, “zero leakage”, fixed microsecond latency and autonomous self-healing. The simulated decision rate describes a finite dataset. Real-call tests establish outcomes only for their recorded scenarios.

This project provides an experimental implementation for explicit policy and MCP call verification. A skill containing the documentation cannot enforce runtime permissions on its own. Enforcement requires traffic to pass through the program and a trusted upstream. Base capability claims on the implementation, tests and threat model.
