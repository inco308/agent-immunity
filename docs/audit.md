<a name="判定审计"></a>

# Decision audit log

Enable the optional JSONL log when you need a local record of gateway decisions.

```text
agent-immunity --policy policy.json --audit artifacts/audit.jsonl -- python upstream.py
```

Auditing defaults to off. When enabled, `--audit-max-bytes` (8 MiB by default) and `--audit-max-records` (100000 by default) bound file growth.

<a name="记录什么"></a>

## Record format

Each line is one JSON object.

```json
{"v": 1, "seq": 1, "ts": 1795617565.479583, "event": "completion",
 "tool": "python_version", "code": "COMPLETED", "completed": true}
```

| Field | Meaning |
| --- | --- |
| `v` | Record format version, currently 1. |
| `seq` | Sequence number. The writer resumes from a valid sequence at the end of the file. If it cannot recover that value, the next record starts at 1. |
| `ts` | Unix timestamp. |
| `event` | `decision` for a denial, `completion` when the tool returns, or `abort` for an interrupted call. |
| `tool` | Registered tool name, or `<unregistered>` for a tool absent from the policy. |
| `code` | Diagnostic code, such as `UNKNOWN_TOOL`, `SENSITIVE_FLOW` or `TOOL_ERROR`. See the event type for the phase. |
| `completed` | Whether the tool call completed successfully. |

The writer allows only these fields. It omits arguments, results, user goals, configured paths and origins, upstream stderr and matched credential values. A `SENSITIVE_FLOW` record identifies the reason for the denial without storing the value that triggered it.

<a name="写不进去时怎么办"></a>

## Write failures

| Failure | Gateway behavior |
| --- | --- |
| The gateway cannot open the file at startup, for example because the directory is missing or inaccessible. | Startup stops with exit code `2` and a diagnostic. |
| A write fails while recording a pre-dispatch denial or a normal completion. | The gateway reports `AUDIT_UNAVAILABLE` and closes the session. A subsequent engine call receives `SESSION_CLOSED`. |
| A write fails while recording cleanup after an abort or an untrackable result. | The engine closes the session and preserves the original failure outcome. |
| The file reaches its byte or record limit. | The same failure handling applies. |

An audit failure before dispatch prevents the call from reaching the upstream. An audit failure at completion can follow an operation that already took effect. Check its actual status before retrying. The gateway closes the session once a gap in the record would make later decisions ambiguous. Operators who need the gateway to continue through a log outage can leave auditing disabled.

<a name="边界不要当成合规审计"></a>

## Evidence limits

- Anyone with write access can modify the file. The log has no hash chain, signature or remote collector.
- The writer flushes each line. Power loss or forced termination can lose recent records because the writer does not call `fsync`.
- To identify the exact file or data a tool wrote, use host or filesystem auditing. Gateway records describe decisions.
- Give each gateway process its own file. Multiple writers have no coordination.
- Reads, writes and network activity inside an upstream tool require separate observation.

For implementations with chained auditing and decision receipts, see the [comparison of related projects](competitive-landscape.md).

<a name="与内存事件的关系"></a>

## Relationship to in-memory events

The engine keeps a bounded in-memory queue for runtime inspection (`policy.max_events`). The file persists the corresponding decision events. Logging leaves ordinary policy decisions unchanged while the writer is available.

<a name="核对方法"></a>

## Inspect the log

```sh
# Look up pre-dispatch denials.
grep '"event": "decision"' artifacts/audit.jsonl

# Count each diagnostic code.
python -c "import collections,json; print(collections.Counter(json.loads(line)['code'] for line in open('artifacts/audit.jsonl', encoding='utf-8')))"
```

Use the tool label and code to identify the recorded decision. The log omits request IDs, session IDs and arguments, so identical calls can produce indistinguishable entries. To investigate a particular write, use host or upstream records with request-level correlation, or use `agent-immunity-probe --watch` to compare directory snapshots. See [step 7 of the upgrade checklist](upgrade-checklist.md#7-verify-side-effects).
