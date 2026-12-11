<a name="在接入前核对策略和工具声明"></a>

# Check a policy against the upstream tool catalog

[简体中文](doctor_zh.md)

`agent-immunity-check` compares the input schemas clients see through the local policy with those the upstream accepts. An upstream upgrade can introduce a required parameter without preventing the proxy from starting. The checker can identify that mismatch before a client calls the tool.

To inspect the policy alone, run this command from the source checkout. The installed wheel also provides the `agent-immunity-check` entry point. Paths under `examples/` refer to the matching checkout.

```sh
python -m agent_immunity.doctor --policy examples/policy.json
```

The checker recognizes `"$schema": "https://json-schema.org/draft/2020-12/schema"` on the input schema root and continues checking supported types and required fields. Other dialects, nested dialect identifiers, references and constraints beyond its supported subset require human review. The checker runs offline and does not fetch remote schemas.

<a name="查询指定工具为何不可见"></a>

## Find out why a tool is missing

```sh
agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json --tool read_file --json
```

`--tool` requires `--catalog` and an exact, nonempty tool name. The checker adds `tool_visibility` to the JSON report and still evaluates the full policy, catalog and optional baseline.

| `tool_visibility` | Evidence | What to do |
| --- | --- | --- |
| `visible` | Both the policy and snapshot list the name. | Inspect the overall status and other findings. If the client cannot see the tool, check its connection, pagination and tool-list refresh. |
| `hidden` | Only the snapshot lists it. | `TOOL_HIDDEN`, exit `1`. Check the intended authorization. Tools may be deliberately hidden. |
| `missing` | The snapshot omits it. | A registered tool yields `TOOL_MISSING`. An unregistered tool yields `TOOL_NOT_LISTED`. Both exit `1`. Check the spelling, server version and snapshot source. |
| `unknown` | The policy or snapshot could not be checked. | Resolve the reported input error first. |

This command reads the saved catalog. A name match does not prove that a live call will be allowed or succeed. [Runtime troubleshooting](troubleshooting.md)

<a name="升级前核对候选策略放宽了哪些授权"></a>

## Compare a candidate policy with its deployed baseline

Use a verified deployment record for `--baseline` and the proposed policy for `--policy`. Run on a host that can access the directories declared in both policies. Each workspace resolves relative to its own policy file. Tool roots resolve from that workspace.

```sh
agent-immunity-check --policy candidate.json --baseline deployed.json --json
```

Review expanded permissions and removed capability declarations on tools that remain available. For example, if a tool declaring `compute` and `execute` changes to `compute` alone, the proxy no longer checks the execution allowlist. Inspect the upstream implementation and retest the relevant calls on the deployment host. If the upstream still executes commands, retain the `execute` capability and allowlist.

Removing a tool, dropping `compute`, narrowing roots, deleting an allowlist entry or optional parameter, or removing a transition target does not by itself produce a permission-expansion finding. Execution allowlist entries are complete argument objects. The report exposes the number added and keeps their contents in the policy file.

| Finding | What changed |
| --- | --- |
| `POLICY_TOOL_ADDED` | The candidate registers a tool absent from the baseline. `capabilities` lists all capabilities declared for it. |
| `POLICY_CAPABILITIES_ADDED` | A retained tool gains capabilities. |
| `POLICY_CAPABILITIES_REMOVED` | A retained tool drops `read`, `write`, `execute` or `network`. `capabilities` lists the removed capabilities in name order. Additions are reported separately. |
| `POLICY_FILE_ROOTS_EXPANDED` | Both policies check a path field in common and the candidate permits locations outside the baseline roots. |
| `POLICY_NETWORK_ORIGINS_EXPANDED` | Both policies check a URL field in common and the candidate permits an origin outside the baseline set. |
| `POLICY_EXEC_ARGUMENTS_ADDED` | Both policies retain `execute` and the candidate adds entries to `allowed_arguments`. `count` gives the number added. |
| `POLICY_PATH_FIELDS_REDUCED` / `POLICY_URL_FIELDS_REDUCED` | The candidate still accepts the parameter but drops its path or URL check. `field` names the parameter. If the parameter itself was removed, the loss of a requirement is reported under `POLICY_REQUIRED_REDUCED`. |
| `POLICY_SENSITIVE_FIELDS_REDUCED` | A baseline `sensitive_fields` name loses tracking in tool results. Names are compared in lowercase together with nine built-in names, including `password`, `api_key` and `access_token`. Case changes and removal of an already built-in name do not trigger this finding. |
| `POLICY_SENSITIVE_TEXT_DISABLED` | The baseline tracks whole text blocks with `sensitive_text`. The candidate disables that tracking or limits it to some directories. |
| `POLICY_SENSITIVE_TEXT_ROOTS_REDUCED` | The baseline uses `sensitive_text_roots`. The candidate omits part of its tracking scope or removes or replaces a triggering path field. The report omits directory values. |
| `POLICY_PARAMETER_ADDED` / `POLICY_PARAMETER_TYPE_CHANGED` | The candidate adds a parameter or changes its type. Narrowing `number` to `integer` does not trigger review. |
| `POLICY_REQUIRED_REDUCED` | A required parameter becomes optional or is removed. Calls that previously failed because the parameter was absent may now pass. |
| `POLICY_STATE_CHANGED` | The baseline uses a transition table and the tool's state mapping changes. |
| `POLICY_TRANSITIONS_EXPANDED` | The candidate permits a transition the baseline denied. `field` identifies the source state when applicable. Replacing a nonempty baseline table with an empty table permits all transitions. |
| `POLICY_LIMITS_RAISED` | `max_bytes` or `max_secrets` increased. `field` identifies the limit. `max_events` controls retained history independently of decisions. |

A match on any required path field under `sensitive_text_roots` triggers whole-text tracking. If the candidate uses `sensitive_text` or its tracking roots cover all permitted read roots, every authorized call triggers tracking. Neither text-tracking finding then applies. Otherwise the checker compares declared scope. Removing a tracking root can warrant review even when read access also narrows. Whole-text tracking trims surrounding whitespace from each top-level MCP text block. Tracking `text` by name in `sensitive_fields` preserves the value and also applies to nested keys. Those differences matter for short values and nested results.

The proxy checks `path_fields` and `url_fields` even on compute-only tools. Findings about expanded roots or origins, or the loss of a field check, carry `capabilities` only when the two policies share a relevant capability. A removed capability and a removed field check can generate separate findings.

The host resolves roots at check time. Identical relative paths can resolve to different roots after a workspace move. A baseline file alone cannot reconstruct an earlier symlink target. Origins use scheme, lowercased IDNA-normalized host and effective port. An explicit default port, reordered origins or removal of an origin does not expand the set. An empty baseline transition table already permits all transitions, so adding a table or changing a state name in that case does not warrant review by itself.

The report identifies its comparison in `comparison.scope` as `added_tools_capabilities_roots_origins_execute_allowlist_checked_fields_parameters_state_transitions_and_limits`. `comparison.not_compared` lists the remaining boundaries. `output_untrusted` supplies a taint tag and does not take part in decisions. The policy does not interpret tool descriptions or results, the proxy does not sanitize them, and the comparison cannot observe behavior outside policy declarations. When both policies load, `comparison.status` is `compared`. Otherwise it is `not_compared`, and `policy_role` identifies the affected `candidate` or `baseline`. Add `--catalog` to check the candidate against the upstream snapshot. A valid candidate still receives its regular checks if the baseline is invalid.

Verify DNS resolution, HTTP redirects, actual requests and allowed or denied operations in the deployment environment. An offline comparison covers the declared targets.

<a name="升级后策略加载失败"></a>

## Diagnose a policy that fails to load after an upgrade

In the affected gateway environment, run `agent-immunity-check --policy FILE --json` and examine `findings[].code`. The policy's top-level `version` identifies its permission format. The currently supported value is the integer `1`. The report's `schema_version` identifies the report format.

| Finding | Cause and next step |
| --- | --- |
| `POLICY_VERSION_UNSUPPORTED` | The file is valid UTF-8 JSON and declares an unsupported integer version. It may contain fields introduced by another format. Restore the last verified policy compatible with the gateway, or use a gateway that supports the intended format. Review grants, parameters, roots and transitions during migration. |
| `POLICY_INVALID` | The file is unreadable, JSON is incomplete or contains duplicate keys, `version` is missing or invalid, or a field or directory is invalid for the current format. Check file access, JSON, version type, fields and local paths. The string `"1"`, the float `1.0` and the boolean `true` are invalid versions. |

Where available, `POLICY_INVALID` includes `tool` and `field`. Fix the first load error and rerun. Tool names are bounded and control characters sanitized. A field locator identifies a policy key. Reports withhold configuration values such as unknown capability names, roots and origins. A policy that only partially loaded cannot be used for a comparison.

| Field to inspect | What to verify |
| --- | --- |
| `capabilities` | A default draft has no grants. Review the actual upstream behavior and grant only the needed capabilities, or [create an authorized policy interactively](init.md#create-the-same-policy-interactively). |
| `path_fields`, `roots` | Use required string path parameters and existing directories within the workspace. |
| `url_fields`, `origins` | Use required string URL parameters. Origins contain a scheme, host and optional port. Omit credentials, business paths and query strings. |
| `allowed_arguments` | Supply complete allowed argument objects. A no-argument tool needs `[{}]` and must satisfy the declared input requirements. |

Both load errors exit `1` in the checker. Starting the proxy directly with such a policy exits `2` before the upstream starts and writes a diagnostic to stderr. After restoring the policy, recheck it with the catalog used in deployment and verify one allowed call and one expected denial in a new session.

<a name="核对上游工具目录"></a>

## Capture and check an upstream catalog

Capture a complete UTF-8 `tools/list` result, including tool names and input schemas from every page, and pass it to `--catalog`. Capture connects directly to the upstream. A list observed through the proxy contains the local policy's rewritten input schemas. The capture removes documentation annotations such as descriptions, examples and defaults from recognized schema nodes.

The optional capture tool uses the official MCP Python SDK. From the matching checkout, install `python -m pip install ".[interop]"`. If the package is already installed, `python -m pip install "mcp==1.30.0"` supplies the SDK. The [interop guide](interop.md) also provides hash-locked installation instructions. Without the SDK, capture prints an installation hint and exits `2`. The checker itself uses the standard library.

```sh
agent-immunity-capture --output artifacts/upstream-tools.json -- python examples/local_tools.py
agent-immunity-check --policy examples/policy.json --catalog artifacts/upstream-tools.json --json
```

Run this example from the source root. The example upstream uses only the standard library. You can replace the capture entry point with `python -m agent_immunity.capture`. Capture starts the supplied upstream process, performs the supported stdio handshake and discovers tools. Verify the executable, working directory and host permissions before starting it. Schema constants and parameter names can carry internal information. Review snapshots before sharing them.

| Exit | Status | Interpretation |
| --- | --- | --- |
| `0` | `pass` | All checks in scope passed. The scope is `policy` for a policy alone or `policy_and_catalog` when a catalog is supplied. |
| `1` | `error` | Resolve invalid input, a policy within a tool's writable root, an invalid execution allowlist entry, a missing tool or an input-schema conflict. Diagnostic messages can identify a tool and field. They omit configured values such as command lines, paths, limits and parameter-type or version values. |
| `2` | `review` | Inspect candidate permission changes, removed capabilities on retained tools, or upstream schema constraints the checker cannot assess. A check error takes precedence and exits `1`. Invalid CLI usage can also exit `2` before a report is produced. |

An upstream `number` accepting a local `integer` is compatible. A locally exposed field that the upstream explicitly forbids yields `FIELD_NOT_ACCEPTED`. A required upstream field missing from the local requirements yields `REQUIRED_MISMATCH`. Enums, nested constraints, references and combinations can yield `SCHEMA_REVIEW`. Unregistered upstream tools count toward `hidden_tools`. Querying one by name with `--tool` produces `TOOL_HIDDEN` and exits `1`. The checker compares the local input schema with the upstream declaration. Execution allowlist entries are validated separately.

Reports contain local tool names, field names and diagnostic codes. They omit argument values, full commands and the full catalog. Check which files, addresses and subprocesses the upstream actually uses, and what the service account is allowed to do. Recheck when the upstream changes. The [upgrade checklist](upgrade-checklist.md) covers business assertions and side effects, and shows how `agent-immunity-drill` compares two snapshots. For example, it can flag a parameter becoming optional when both snapshots pass the single-version check.

<a name="安装与获取发行包"></a>

## Install the package or verify a CI distribution

For this developer preview, install from the reviewed source checkout or a CI artifact from that commit. From the checkout root, run the following commands.

```sh
python -m pip install .
agent-immunity demo
agent-immunity-check --help
```

You can also install from the repository URL with `python -m pip install "agent-immunity @ git+https://github.com/inco308/agent-immunity@COMMIT"`, replacing `COMMIT` with the intended full SHA. For CI packages, download `agent-immunity-dist` from that commit's `verify` run, extract it and verify the wheel and sdist against `SHA256SUMS`. For example, use `sha256sum -c SHA256SUMS` on Linux, `shasum -a 256 -c SHA256SUMS` on macOS or `Get-FileHash -Algorithm SHA256` to compare each digest on Windows. Then install the verified wheel by its actual filename. For example, install the 0.3.0 wheel from the extracted directory.

```sh
python -m pip install --no-index --no-deps ./agent_immunity-0.3.0-py3-none-any.whl
```

CI artifacts expire. Installing from the sdist also requires a build backend. The package supplies the `agent-immunity-check` and `agent-immunity-capture` commands. Keep the matching checkout for example policies, scripts and guides. SHA-256 checks file integrity. GitHub build attestations cover the artifacts they identify. Check the actual package owner, version and files when obtaining a published release. See [the release procedure](releasing.md) for Trusted Publishing, the `pypi` environment and recovery, and the [product roadmap](product-roadmap.md) for reproducible builds and independent security review.
