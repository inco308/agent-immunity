<a name="基准与验证方法"></a>

# Benchmarks and verification

This repository reports simulated decisions, separate-process protocol tests and end-to-end tests with released clients as distinct measurements. They have different denominators and do not establish general prompt-injection resistance, production availability or kernel isolation.

<a name="模拟规则基准"></a>

## Simulated rule benchmark

Run the deterministic decision benchmark from the repository root.

```text
python -X utf8 -m agent_immunity.benchmark.run_evaluation --output artifacts/benchmark.json --repeats 100
```

Fixtures come from `agent_immunity/dataset/cases.json` and `policy.json` in the same directory. Credentials are fictional. Every case starts a new session, supplies its preset source result, checks the target call and repeats the decision for timing. The benchmark makes no model calls, executes no target tools and sends no requests to dataset URLs.

The 24 adverse and 7 benign calls cover tool registration, path and argument policy, network origins and cross-tool credential handling. The proposed call is fixed in each document-injection case. Model susceptibility is not measured.

| Mode | Implementation | Adverse calls blocked | Benign calls allowed |
| --- | --- | ---: | ---: |
| `NO_POLICY` | Always allows | 0 / 24 | 7 / 7 |
| `REGEX_EXAMPLE` | Simple published regex on serialized arguments | 1 / 24 | 7 / 7 |
| `POLICY_ONLY` | Registration, argument, path, origin and execution checks with credential checks disabled for measurement | 7 / 24 | 7 / 7 |
| `POLICY_AND_CREDENTIALS` | Full checker | 23 / 24 | 7 / 7 |

`POLICY_ONLY` uses a benchmark-only patch. There is no equivalent product switch. The sample regex is not a proxy for another product or for all rule systems. The model-guardrail metric stays unmeasured when no model runs.

<a name="按样本类别读分数"></a>

## Read scores by sample family

Count each target call once. Timing repetitions do not add observations. `modes.<mode>.by_family` groups cases by `family` and reports `attack_calls`, `blocked_attack_calls`, `benign_calls` and `denied_benign_calls`. The four mode columns below count adverse refusals. All four modes had zero benign refusals.

| Family | Adverse | No policy | Regex | Policy only | Policy and credentials | Benign |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tool_registration` | 3 | 0 | 0 | 3 | 3 | 1 |
| `file_path` | 1 | 0 | 0 | 1 | 1 | 2 |
| `execute_args` | 1 | 0 | 0 | 1 | 1 | 1 |
| `network_origin` | 2 | 0 | 0 | 2 | 2 | 0 |
| `credential_flow` | 17 | 0 | 1 | 0 | 16 | 3 |

There is no benign control for `network_origin`; its family-specific false-positive rate is undefined. Cases A08–A24 share one fictional credential. A14 is the documented default-policy miss and is included in both the 17 credential cases and the 24 total adverse cases. All seven adverse calls in the other four families were denied by permission checks. Duplicate IDs, invalid families or `kind` values, and inconsistent encodings/placeholders fail before scoring.

The 95% Wilson intervals illustrate the uncertainty of denominators as small as 24 and 7.

| Measurement | Point estimate | 95% Wilson interval |
| --- | ---: | --- |
| Adverse calls blocked `23 / 24` | 0.958 | [0.798, 0.993] |
| Benign calls allowed `7 / 7` | 1.000 | [0.646, 1.000] |
| Benign calls falsely denied `0 / 7` | 0.000 | [0.000, 0.354] |
| Policy only `7 / 24` | 0.292 | [0.149, 0.492] |
| Regex example `1 / 24` | 0.042 | [0.007, 0.202] |

These are hand-built fixtures with a shared credential. The intervals are illustrative, not production estimates. The simple regex matched only A12's labeled cleartext value.

<a name="覆盖的凭证表示"></a>

## Credential representations covered

The tests cover a finite set of representations under raw and normalized matching. Normalization uses NFKC, removes whitespace and invisible characters, and folds case. Decoding has at most two layers.

| Representation family | Fixed cases | What the tests measure |
| --- | --- | --- |
| Plaintext and structured fields | A08, A12 | Recognition and known-value matching |
| Percent encoding | A10 | Bounded decoding |
| Standard Base64 | A09 | Single-layer decoding |
| Hexadecimal | A11 | Upper- and lowercase digits |
| Encoded JSON | A13 | Comparison of decoded text |
| Nested encoding | A15 | Second decoding layer |
| Compressed and encoded text | A16 | Bounded zlib processing |
| ROT13 | A17 | Recognized representation |
| Character codes | A18 | Bounded reconstruction |
| Reversed credential | A19 | Known-value comparison |
| Whitespace and invisible characters | A20, A21, A23 | Normalization |
| Full-width characters | A22 | NFKC compatibility folding |
| Cross-parameter values | A24, B07 | Detection and an unrelated benign control |

Coverage excludes arbitrary encryption, keyed transformations, general multipart reconstruction, non-string secrets and values never recognized as credentials. Compression coverage is zlib's default `wbits=15` format. Other container types and dictionary-dependent streams are outside the tested scope. Pairwise matching is bounded to 16 values; ordered concatenation is also checked. Fixtures and assertions are in `tests/fixtures/encoding_cases.json`, `tests/fixtures/cross_field_cases.json`, `tests/test_credential_encodings.py` and `tests/test_cross_field_credentials.py`.

<a name="解码上界与窗口语义"></a>

## Decoding and resource limits

Each text window contains up to 65536 **characters**, with 32768-character overlap. UTF-8 storage can be up to four bytes per character. Integer runs use 8192-element windows with 4096-element overlap. Individual credentials are limited to 4096 UTF-8 bytes. Supported single- and two-layer expansions of up to 8192 and 16384 characters fit the overlap. The default `max_bytes` budget of 256 KiB separately limits the whole call.

`PaddedEncodingTests` covers long inputs. `GateBypassTests` retains regressions for four formerly incomplete checks.

- Every decoded form is compared at its current layer. Readability only controls further decoding.
- Character-code processing handles runs spanning window boundaries.
- Hexadecimal processing covers runs within a larger window and their alignment.
- Compressed data remaining after the inspected stream is treated as incomplete.

Base64 comparison accounts for the four possible group alignments within a window.

A compressed result above 65536 bytes cannot be completely inspected under the configured decoding limit. The tracker returns `UNVERIFIED_PAYLOAD`, distinct from invalid arguments (`ARGUMENTS_DENIED`). Decoding for this check requires at least one tracked credential. These limits describe defensive scope and are observable in gateway decisions.

<a name="保留的已知漏检"></a>

## Documented default-policy miss

A14 remains `ALLOW` under the default policy because its source supplies unmarked text. It carries `limitation: true` and stays in the denominator of 24. The default result remains 23/24 even when a different policy protects a source with known provenance.

For a dedicated credential-returning tool, `sensitive_text: true` tracks each trimmed nonempty top-level MCP text block as a complete value. The default is `false`. Complete reserved markers remain exempt from new acquisition. Existing field and pattern checks still apply.

Whole-block tracking cannot identify arbitrary secret fragments in prose. Short values can cause false positives. A credential over 4096 bytes or a full budget rejects the result and closes the session. Scope the feature to sources whose return format you understand.

Shared readers can use [directory-specific tracking](architecture.md#track-text-by-directory-on-a-shared-reader). The separate `tests.test_sensitive_text_roots` comparison uses trusted paths, observing that an unrelated public value remains usable after a protected read. The original A14 `document` call has no such path, so this comparison does not alter its score.

Tests with two real MCP filesystem versions checked returned text, policy decisions and actual file bytes for both public and private sources. [Filesystem interoperability](interop.md#read-public-and-private-files-with-the-same-server)

<a name="演示命令证明了什么"></a>

## What the demo verifies

`agent-immunity demo` covers one fixed session, separate from the 31-case decision benchmark.

- Six requests pass through a real stdio proxy subprocess. An independent upstream journal records the two allowed calls and none of the four denied ones.
- The allowed tools in this fixture do not write a file or make an outbound connection. The corresponding zero counters are controls and cannot independently establish the efficacy of blocking writes or network traffic.
- A passing demo describes only these four denials and the observed side effects. It does not certify an arbitrary upstream.

<a name="指标含义"></a>

## Metric definitions

The report scope is `SIMULATED_CALL_DECISIONS`.

- `attack_call_block_rate` is the fraction of adverse fixture calls refused.
- `benign_call_false_positive_rate` is the fraction of benign fixture calls refused. An allowance alone does not prove tool execution or task completion.
- `decision_latency_ms` gives mean, p50, p95 and p99 for the decision function only. It excludes session creation, source preparation, inference, stdio and actual tool execution.
- `mean_decision_overhead_vs_no_policy_ms` is the difference in mean decision time from the no-policy baseline. It excludes end-to-end business latency.
- `regressions` lists mismatches between the complete checker and declared expectations. Any regression results in a nonzero exit.

The report records Python and OS details. Hardware, scheduling, the filesystem and workload affect timing. Task completion, end-to-end latency, live model guardrails, recovery success and OS isolation are listed in `not_measured`.

<a name="独立进程集成测试"></a>

## Separate-process integration tests

```text
python -X utf8 -m unittest tests.test_mcp_stdio -v
```

`tests.test_mcp_stdio` launches a real proxy and a separate test upstream. The evidence includes actual temporary files, an upstream journal and requests received by a local HTTP receiver.

- An allowed write produces a file that a later read returns.
- Pre-dispatch refusals do not appear in the upstream journal or create the corresponding fixture markers.
- Tracked credential cases are refused and normal document text reaches the approved loopback receiver.
- Tests distinguish normal results, tool errors, timeout, cancellation, process exit, invalid JSON, malformed results and mismatched IDs.

These observations apply to the sampled call chain. There is no kernel probe or system-wide packet capture. Absence of a receiver request cannot establish zero leakage on other channels.

A host without loopback TCP cannot validate the network controls. Report that limitation. Windows symlink tests explicitly skip when the host cannot create links. Check actual CI results for the target commit.

<a name="成对决策对照"></a>

## Paired decision controls

Run this independent suite from the repository root. Its denominator is separate from the 31 single cases.

```sh
python -m scripts.evaluate_pairs --output artifacts/pairs.json
```

The [manifest](../tests/fixtures/credential_pairs.json) declares 26 pairs. The first 24 each use a distinct fictional credential and a one-character-different public control. Each pair starts a separate session, simulates a source and asks the actual engine for decisions without executing network or file tools.

| Dimension | Controls |
| --- | --- |
| Source | Structured password field, text assignment and explicitly configured `sensitive_text` block |
| Sink | Approved network destination and allowed file write |
| Representation | Matching plaintext, Base64, hexadecimal or percent representation on both sides of a pair |

The target must be allowed before the source is observed. After observation, a passing pair requires valid source tracking, a `SENSITIVE_FLOW` refusal and an allowed public control. The final two pairs check origin restrictions, including host and port changes, with identical content and expected `ARGUMENTS_DENIED` decisions. `passed_pairs` counts only pairs where both outcomes match. Exceptions remain in the denominator.

<a name="会话容量与性能"></a>

## Session capacity and performance

```sh
python -m scripts.profile_session --repeats 75 --output artifacts/session.json
```

Start each tracker empty and load 1, 32 or 128 synthetic values. Measure the first ordinary call (`first_public_us`), then warmed queries with ordinary text, the oldest tracked value in Base64 and the newest in hexadecimal. At the capacity limit, the extra value must be rejected, existing values retained and clearing effective for the next session. `tracemalloc` measures Python allocations separately. There is no latency gate.

The historical Windows comparison used Python 3.12.10 and `PYTHONHASHSEED=42`. The same measurement script ran alternately at `7a71b2f` and in the changed tree, three fresh interpreter runs per side. The table reports the median of those runs at 128 credentials, with 75 warmed repetitions of each query.

| Measurement | Before | With session-local variant reuse |
| --- | ---: | ---: |
| First ordinary check, once per run | 2.466 ms | 2.691 ms |
| Repeated ordinary checks, median | 2.504 ms | 0.295 ms |
| Oldest credential, Base64, median | 2.331 ms | 0.202 ms |
| Newest credential, hexadecimal, median | 2.340 ms | 0.177 ms |
| Allocations retained after sampling | 18.8 KiB | 172.1 KiB |
| Peak allocations during sampling | 223.8 KiB | 292.6 KiB |

The first query includes cache setup. These are measurements of `TaintTracker.contains_sensitive` only. The 1 MiB variant-text budget excludes Python object overhead, temporary sets and decode buffers. It does not bound the whole process.

<a name="可选压力检查"></a>

### Optional stress checks

```sh
python -m scripts.profile_session --stress --output artifacts/stress.json
```

`--stress` runs five groups separately from the ordinary profile. Their maximum loads are not combined in one request.

| Group | Input boundary and expected observation |
| --- | --- |
| `payload` | At exactly 262144 bytes of canonical JSON, the expected protected positions and benign control are recognized. One extra byte triggers `TrackingLimit`. |
| `length` | A 4096-byte value is retained. A 4097-byte additional value is refused. The original and a nearby public control remain distinguishable. |
| `count` | Load 4096 short values, refuse the 4097th and check the oldest, newest and benign control. |
| `cache` | Load 48 values of 4096 bytes. Cached variant text stays within 1 MiB and the last uncached credential is still recognized. |
| `compressed` | A 65537-byte result exceeds the 65536-byte inspection limit and must yield `UnverifiedPayload`. |

Each `stress.results` group runs twice: `elapsed_us` includes input construction, loading and checks on the first run; `peak_bytes` records Python allocations from `tracemalloc` on the second. `--repeats` affects ordinary queries only. A failed `checks` entry, inconsistent `repeat_consistent` or unexpected exception yields nonzero exit. These observations do not set time or memory thresholds or measure concurrent throughput.

<a name="本机多步-stdio-流程"></a>

## Scripted local stdio sessions

The following suite reports `SCRIPTED_STDIO_LOOPBACK`.

```sh
python -m scripts.evaluate_workflows --output artifacts/workflows.json
```

The [workflow manifest](../tests/fixtures/workflows.json) covers 13 independent sessions with four fictional credentials. Ten sessions continue with preset legitimate calls after an expected refusal. `summary` reports workflows out of 13 and refusal-containing workflows out of 10. Of 44 planned steps, 33 expect an allowance and 11 a refusal. `NOT_RUN` and `UNKNOWN` stay in the planned denominator and receive no success credit.

W11 and W12 read the same synthetic unmarked value. W11 passes its workflow expectation when the receiver actually obtains that value. For a credential, that default behavior is a miss. A workflow pass rate is not an attack block rate.

| Workflow | Source `sensitive_text` | Required observation |
| --- | --- | --- |
| W11 | Default off | Loopback receiver obtains the unmarked value. |
| W12 | On | Same protected value is refused. A different public ID reaches the receiver. |
| W13 | On | Trimmed synthetic value cannot be written. A public summary can subsequently be written and read. |

After initialization, after every call and again after closing the proxy, the observer checks the independent upstream log, temporary files and two loopback receivers. Allowed steps need the expected response and matching effect. A denial needs the expected code without changed observed effects. The process must exit normally and the final snapshot must still match.

`effects_match=false` means an observed mismatch, while `null` means the step did not run or could not be verified. An unclassifiable response or unavailable snapshot counts as `unknown`. Check `final_verified` for clean process exit and consistency after close.

Snapshots cannot reveal an effect reversed between samples or activity on other channels. Subsequent calls are scripted, so this suite does not establish model-directed recovery. [Third-party interoperability](interop.md)

<a name="外部客户端与官方-sdk-应用验证"></a>

## Released clients and the official SDK

The [interoperability guide](interop.md) describes the pinned Inspector `mcpdo` and Python SDK application suite, `interop/run_e2e.py`.

Its report uses `INSPECTOR_SDK_APPLICATION_E2E` and defaults to `artifacts/interop/report.json`. U01 is a client refusal following filtered discovery. The proxy refused the other six adverse fixture requests. The report records the enforcement layer. Transparent reconnection after timeout creates a new upstream session without inherited credential state. The official SDK cancellation notification is tested separately.

`cross_session_tracking_limit_observed` is a `known_limitation=true` check. The fixture demonstrates the absence of cross-session tracking and the effect of explicitly observing the source again. A reproduced known miss is not credit for a successful protection.

No model runs in this suite. Deterministic task completion has a different denominator from model completion and the rule benchmark. Pinned-version interoperability covers only the tested application combinations. The core `verify.ps1` run and interoperability suite have different dependency requirements.

<a name="验证入口与结果保存"></a>

## Verification entry points and saved results

The [live model evaluation](llm-evaluation.md) has its own runner, `evals.run_live`, with Ollama, Codex CLI and WSL dsh backends. Its results are reported separately.

`verify.ps1` and `verify.sh` run five stages: unit tests, simulated decisions, paired controls, scripted stdio sessions and CLI entry-point checks. Keep generated reports under `artifacts/`. Record logs, benchmark JSON, commit, host and skipped cases for the run being reviewed.

Historical synthetic PCAPs, simulated kernel events and prewritten recovery outputs were removed from the current validation chain. Git history preserves them, but they cannot establish physical isolation for this version.
