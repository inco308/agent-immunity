<a name="安全边界与问题报告"></a>

# Security boundaries and private reporting

Agent Immunity 0.3.0 is an experimental developer preview. For tool calls sent through its proxy, it enforces an explicit local policy and checks a bounded set of credential representations.

<a name="受信部分"></a>

## Trusted components

Trust the proxy, Python runtime, local policy, upstream executable and upstream configuration. Declare every capability and argument channel the tool actually uses. A tool classified solely as `compute` receives none of the checks that require `execute` or `network`.

Store policy and executable files outside tool-writable locations. The in-memory policy applies to one session. The next launch reads from disk. Upstreams inherit host account permissions and the host environment by default. Limit credentials, filesystem access and process privileges at the host.

Route protected calls through the proxy. Direct upstream connections, other MCP sessions and actions performed by the client itself are outside its enforcement.

<a name="覆盖的行为"></a>

## What the proxy enforces

Before forwarding, the proxy validates tool registration, argument shape, declared paths and network origins, and exact execution allowlists. For `network`, `write` and `execute`, it also checks supported credential representations. A pre-dispatch refusal prevents that call from reaching the upstream. `RESULT_REJECTED` and a completion-stage `AUDIT_UNAVAILABLE` occur after the operation may already have taken effect. If the stage is unclear, verify the actual state before retrying. [Runtime troubleshooting](docs/troubleshooting.md)

Untrusted origin and sensitive content are tracked separately. The gateway commits a state transition only after a successful tool result. Protocol errors, timeouts or failure to track a result close the session to avoid relying on incomplete state.

<a name="已知不覆盖的行为"></a>

## Limits of protection

- The proxy provides no kernel interception, container, microVM, process-memory isolation or sandbox for malicious upstreams. Side effects produced by an upstream at startup or within an allowed call are outside argument inspection.
- Tool descriptions and responses can contain untrusted instructions. The client receives these materials. A provenance tag alone does not prohibit later actions or certify model context.
- Normal tool results can expose credentials to the client. Model-provider requests, chat output and other connections outside the proxy are outside the subsequent tool-argument checks.
- Credential matching uses raw values, Unicode normalization and a finite set of representations. It scans at most two decoding layers and supports pairwise checks of up to 16 parameter values. Text windows contain 65536 characters with 32768-character overlap. Compressed data that exceeds the inspection limit is refused. Arbitrary transformations, encryption, non-string secrets, general multipart reconstruction and secrets without a recognized source are outside the guarantee. Ordinary text can also produce false positives. [Measured credential coverage](docs/benchmark_guide.md#credential-representations-covered)
- Complete `[REDACTED]`, `[MASKED]`, `[FILTERED]` and `[REMOVED]` values and their angle-bracket equivalents are reserved when acquiring new candidates, after trimming and case folding. Existing credentials and other values are still checked. Text alone cannot distinguish a real secret identical to a reserved marker.
- Path and URL checks cover declared top-level fields. The maintainer and trusted upstream must account for any other parameter that causes filesystem or network activity.
- Canonical path checks cannot eliminate hard-link ambiguity, link replacement or other races after validation. An origin allowlist does not constrain resolved IP addresses, proxies, redirects or additional requests made by the upstream.
- Termination, cancellation and timeout cannot guarantee rollback or cleanup of descendants. When a queued `tools/call` loses its result, the error carries `data.agent_immunity = {"outcome": "unknown", "automatic_retry": false}`. Policy refusals and errors before queuing omit that marker. A disconnected client may receive no error at all. **A missing marker does not establish that a retry is safe.** [Unknown tool outcomes](docs/mcp_integration.md#when-a-tool-call-outcome-is-unknown)
- Optional `--audit` JSONL records contain timestamps, sequence numbers, tool identifiers, decision codes and completion flags. They exclude arguments, results and user goals. The log has no signature, hash chain or remote collector. Writes are flushed without `fsync`, so power loss can lose the tail. Audit write or capacity failure closes the session. The configured path, its resolved target and its link chain must remain outside tool-writable roots. These checks assume a protected policy file. Upstream stderr is drained and discarded. Releasing in-memory credentials at session close does not guarantee physical erasure.
- The package does not provide multi-tenant isolation, cross-session credential tracking or a denial-of-service guarantee. Frame, queue, credential and event limits bound selected resources.
- `--output-timeout` limits delivery of one whole client frame, by default to 5 seconds. A dedicated writer owns the output stream. If the client stops reading, the proxy ends the session, reaps its direct upstream and stops sending error frames. Successful writing does not prove the client received the frame or that intermediaries retain no copies.

Enforce stronger requirements at the host, in the trusted tool implementation or at an independently validated isolation layer.

The Linux/amd64 Docker reference deployment checks filesystem mounts, non-root identity, effective capabilities, network interfaces and MCP permission decisions inside the same running container. Its results apply to that deployment. [Container scope and verification](docs/container-deployment.md)

<a name="报告问题"></a>

## Report a vulnerability

Include the affected commit, Python and OS versions, a minimal example, relevant redacted policy fields, and expected and actual behavior. Use fictional credentials, temporary directories and local test services. Omit real tokens and user data.

Use **Report a vulnerability** on the repository's [Security page](https://github.com/inco308/agent-immunity/security). GitHub private vulnerability reporting is enabled. Keep sensitive details in the private report rather than public issues, pull requests or discussions.

One maintainer handles reports, without an on-call rotation. The best-effort targets are acknowledgement within 7 days and a fix plan or mitigation within 30 days of confirming the issue. If either target cannot be met, the maintainer will update the private thread.
