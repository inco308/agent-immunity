<a id="上游升级前的验收清单"></a>

# Upstream upgrade checklist

[简体中文](upgrade-checklist_zh.md)

Check that the local policy works with the candidate MCP server, then run the same calls against both versions. Compare the returned data, decision codes and file changes under the watched roots. Verify the installed packages and the actual business outcome separately. An upstream operation may already have taken effect when the proxy rejects its result.

Operator messages default to English. For Chinese help or diagnostics, put `--lang zh` first, for example `agent-immunity --lang zh upgrade --help` or `agent-immunity-drill --lang zh --help`. The gateway generates MCP refusals in English under either terminal language. Upstream text is preserved. A wording change may produce a text difference when replaying an older observation.

<a id="一条命令验收两个版本"></a>

## Check two versions with one command

From the repository root, install the current code and capture dependencies with `python -m pip install ".[interop]"`. In PowerShell, set `$previous` and `$candidate` to the absolute paths of the Python executables in the two independent time-server environments. Follow the [pinned installation steps](interop.md#verify-two-versions-of-the-time-server) to prepare them.

```powershell
agent-immunity upgrade --policy pilot/codex_time/policy.json --calls tests/fixtures/upgrade/calls.json --expect tests/fixtures/upgrade/expectations.json --output-dir artifacts/time-check --old $previous -I -B -m mcp_server_time --local-timezone UTC --new $candidate -I -B -m mcp_server_time --local-timezone UTC
```

For `2025.8.4` → `2025.9.25`, expect exit code `2`. Both versions convert 09:00 UTC to 18:00 in Tokyo. The candidate adds two weekday fields. The [read-only filesystem upgrade](interop.md#compare-read-only-filesystem-server-versions) returns `0`.

- **Execution.** The command starts each version once directly to capture its complete catalog. A policy-check error produces a report and stops the run before any business calls. A review finding lets observation continue. Each version then starts once through the proxy and receives the same ordered calls, with `--record-evidence` and `--require-evidence` enabled. The command does not retry operations, switch deployments or restore files.
- **Workspace.** Both versions use the original policy by default. With `--candidate-policy`, each server starts in its corresponding policy's `workspace`. Give absolute paths for upstream scripts. Both servers really execute the listed operations. For writes, prepare separate workspaces with identical initial contents so the old run cannot change the candidate's inputs.
- **Arguments.** Put all upgrade options before `--old`, followed by the two executables and their individual arguments in order. The command does not parse shell command strings. If an upstream needs its own `--timeout`, use `--old -- OLD_PROGRAM --timeout 10 --new -- NEW_PROGRAM --timeout 10`. The standalone tokens `--old` and `--new` are reserved separators. Repeat `--watch` for multiple roots and add `--watch-content` for bounded content comparison.
- **Verdict.** Exit `0` means pass, `2` requires review and `1` means failure. On both sides, call IDs, order, tools and arguments must match the plan. An upstream error after an allowed call, a denial not explicitly expected in `--expect`, or an incomplete snapshot on either side causes failure. Business values, `exists` and forbidden-path assertions apply to the candidate. `ignore` compares text results and `ignore_structured` applies separately to structured results. Define assertions for the specific business values you need to verify.
- **Files.** Supply a fresh `--output-dir` outside all watched and upstream-writable roots. A complete run writes `old-catalog.json`, `new-catalog.json`, `old-observations.json`, `new-observations.json` and `report.json`. Add `--json` to print the report to stdout. A failed run may leave only some files. Check actual side effects before using a new directory to rerun. Commands, paths, arguments, responses and reports may contain sensitive data. Keep them private.

`upgrade --timeout` defaults to 30 seconds and accepts up to 300. Each direct catalog capture has its own deadline. The proxied handshake and catalog listing share a deadline, and each business call has its own. The proxy receives the timeout too. When `agent-immunity-probe` runs independently, the SDK defaults to 60 seconds and the proxy waits at most 300 seconds per request. After a timeout, verify the upstream state before retrying.

Use the standalone commands below to capture in stages, replay offline or check only one version.

<a id="何时使用"></a>

## When to use this checklist

Use it for a trusted, versioned upstream accessed through the stdio proxy. Establish a reproducible baseline before upgrading.

For OS isolation or protection from a malicious upstream, see [SECURITY.md](../SECURITY.md). Catalogs that change at every startup cannot provide a stable baseline. The observations cover only the calls you run.

<a id="清单"></a>

## Checklist

In command templates, replace uppercase paths and upstream commands with values from your environment.

<a id="1-固定升级前后的版本"></a>

### 1. Pin both upstream versions

Record both versions and the source of each distribution. A floating dependency makes it difficult to establish which pair of servers a catalog comparison tested.

```text
Upstream        mcp-server-time
Before          2025.9.25
After           2026.11.18
Protocol / SDK  MCP 2025-06-18, capture client mcp 1.30.0
```

<a id="2-采集升级前的完整工具目录"></a>

### 2. Capture the complete baseline tool catalog

Capture requires the official MCP SDK. The offline drill reads files and has no SDK dependency. With the project installed, run `python -m pip install 'mcp==1.30.0'` or install the `agent-immunity[interop]` extra. Use `agent-immunity-capture` as shown below. From the repository, `python -m interop.capture_catalog` is also available with the [locked environment](../interop/requirements.lock).

```text
agent-immunity-capture --output artifacts/catalog-before.json -- PREVIOUS_COMMAND
```

Supply a complete `tools/list` snapshot with all pages included. A snapshot carrying `nextCursor` is rejected. Capture strips descriptions, examples, defaults and other documentation annotations at recognized schema nodes, so documentation-only changes do not trigger catalog differences.

<a id="3-跑一次升级前的策略体检"></a>

### 3. Check the policy against the baseline

```text
python -m agent_immunity.doctor --policy POLICY.json --catalog CATALOG_BEFORE.json --json
```

Expect `status` to be `pass`. Resolve baseline findings before upgrading so you can distinguish a new incompatibility from an existing policy problem.

<a id="4-执行升级"></a>

### 4. Install the candidate

Use the upstream's installation method, such as `pip install`, `npx` or replacing the container image. Record the version actually installed. Keep the old version until rollback verification is complete.

<a id="5-采集升级后的目录并跑漂移演练"></a>

### 5. Capture the candidate catalog and compare it with the baseline

```text
agent-immunity-capture --output artifacts/catalog-after.json -- CANDIDATE_COMMAND
agent-immunity-drill \
  --policy POLICY.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --output artifacts/upgrade-drill.json
```

The verdict covers the baseline policy check, the candidate catalog check and the differences between catalogs. Exit `0` means pass, `2` requires human review and `1` means error.

On exit `1`, stop and inspect the findings. `TOOL_MISSING` means the policy names a tool the catalog no longer contains. `REQUIRED_MISMATCH` means the upstream requires a field the policy has not declared as required.

For exit `2`, inspect each entry in `changes`.

| Change | Meaning | What to check |
| --- | --- | --- |
| `TOOL_ADDED` | A new upstream tool | Decide whether to register it. The proxy hides it by default. |
| `TOOL_REMOVED` | A tool disappeared | The policy check normally fails for a registered tool. Check whether the tool was registered. |
| `REQUIRED_STRICTENED` | A field became required | Fix any policy-check error about missing required fields. |
| `REQUIRED_LOOSENED` | A field became optional | The policy check allows this. Verify the server's default behavior in step 6. |
| `PROPERTY_ADDED` / `PROPERTY_REMOVED` | A parameter was added or removed | Check the fields exposed by the policy against the upstream. |
| `TYPE_CHANGED` | A parameter changed type | Check actual values and update the policy type if needed. |
| `PROPERTY_SCHEMA_CHANGED` | A field's schema changed to, from or between boolean declarations | Check whether the field can still be supplied, particularly when its schema is `false`. |
| `ADDITIONAL_PROPERTIES_CHANGED` | The rule for additional fields changed | Check policy parameters that the upstream does not explicitly declare. |
| `ENUM_ADDED` / `ENUM_REMOVED` | An enum constraint appeared or disappeared | Review existing calls and permitted values. |
| `ENUM_NARROWED` / `ENUM_WIDENED` / `ENUM_REPLACED` | Options were removed, added or both | Inspect actual values in the trusted snapshots. |

The drill compares declarations for top-level parameters shared by both versions. If `unit` drops from two enum options to one, it reports `ENUM_NARROWED` for review. `before_count` and `after_count` contain counts only. A side with no enum has `null`. Reordering the options produces no change. Enum arrays must be nonempty and contain no duplicates. The drill does not compare nested parameter enums. The policy check flags constraints it cannot evaluate as `SCHEMA_REVIEW`.

<a id="用候选策略复查升级"></a>

### Check the upgrade with a candidate policy

Keep the original policy. Create the candidate as a separate file in the same trusted directory. If its location changes, recheck the resolution of relative workspace paths. Change only confirmed declarations and review any newly offered tool before granting it access.

In this **offline synthetic upgrade**, the candidate `convert_time` requires a new `locale` argument. The candidate policy adds it to `parameters`. It omits `required`, which makes every declared parameter required under this policy format. After installing the project, run this command from the repository root.

```sh
agent-immunity-drill --policy tests/fixtures/upgrade/policy.json --candidate-policy tests/fixtures/upgrade/policy-synthetic-locale.json --old-catalog tests/fixtures/upgrade/catalog-2025.9.25.json --new-catalog tests/fixtures/upgrade/catalog-synthetic-strictened.json --json
```

| Report entry | Expected result | Interpretation |
| --- | --- | --- |
| `baseline` | `pass` | The original policy matches the baseline snapshot. |
| `upgraded` | `error` | The original policy lacks the new required field, triggering `REQUIRED_MISMATCH`. |
| `candidate` | `review` | The candidate policy resolves the conflict. Its new client parameter triggers `POLICY_PARAMETER_ADDED`. |
| `status` | `review`, exit `2` | Check whether existing callers can supply `locale` before proceeding to business acceptance. |

`changes` contains upstream catalog and observation differences. With `--candidate-policy`, `policy_changes` separately lists changes to the tool names, parameters, types and required fields exposed to clients. An empty array means that this comparison found no differences. `null` means the comparison could not run. Review permission changes in `candidate.findings`, using the same scope as the [baseline policy check](doctor.md).

A baseline error, candidate error or failed business assertion prevents a pass. If the original policy fails the new catalog check but the candidate fixes it, the overall result still requires review. A client-facing input declaration can change even when the upstream catalog is identical. The drill does not edit or deploy a policy. `--output` may update an existing report but cannot point to a file used as input. Without a candidate policy, the drill performs the original two policy checks.

Switch configurations after checking authorization, business results and side effects. Keep the original policy and upstream available for rollback. Step 6 can verify which policy and catalog match the observations. Acceptance covers only the calls actually tested.

<a id="6-业务验收不能省略"></a>

### 6. Verify business behavior

Run **the same fixed inputs** against both versions. A catalog describes the interface but cannot establish what a call returns. Put the calls in a manifest, capture the two runs and compare the observations.

Save this call in `calls.json`.

```json
{"version": 1, "calls": [
  {"id": "convert-tokyo", "tool": "convert_time",
   "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "Asia/Tokyo"}}]}
```

Capture the observations for each version using the SDK environment from step 2.

```text
agent-immunity-probe --calls calls.json --output artifacts/obs-before.json -- PREVIOUS_COMMAND
agent-immunity-probe --calls calls.json --output artifacts/obs-after.json  -- CANDIDATE_COMMAND
```

In `expectations.json`, declare the values the client requires and the paths you expect to vary between runs.

```json
{"version": 1,
 "ignore": ["source.datetime", "target.datetime"],
 "ignore_structured": ["source.datetime", "target.datetime"],
 "expect": [
   {"id": "convert-tokyo", "path": "time_difference", "equals": "+9.0h"},
   {"id": "convert-tokyo", "contains": "T18:00:00+09:00"}]}
```

Run the drill again with both observations and the expectations file.

```text
agent-immunity-drill \
  --policy POLICY.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --old-observations artifacts/obs-before.json \
  --new-observations artifacts/obs-after.json \
  --expect expectations.json \
  --output artifacts/upgrade-drill.json
```

All checks within an assertion must hold. `equals` distinguishes booleans from numbers, including inside arrays and objects. Observation call IDs must be nonempty and unique. Several assertions may refer to the same call.

A failed assertion yields `error` and exit `1`. A field addition, removal, type change or value change yields `review` and exit `2` when no check has failed. A run with no findings or changes yields `pass`. Store observation files as sensitive material because they can contain actual upstream responses.

`ignore` applies to text results. `ignore_structured` applies to MCP `structuredContent`. Each list defaults to empty and matches a listed path and its descendants within its own result. In the example, the datetime fields occur in both results, so both lists include them. If only `ignore` is set, a structured datetime change still requires review. Check the applied rules in `observations.ignored_paths` and `observations.ignored_structured_paths`.

A structured difference carries `source: "structured"` and a business `path` such as `source.datetime`. In a difference, `$` denotes the root of the returned value. For field differences and ignore rules, `["a.b"]` identifies a single member whose name contains a dot, while `a.b` identifies member `b` within `a`. In ignore lists, `$` keeps its legacy meaning of a field literally named `$`.

The probe joins MCP text blocks, keeps the first 262144 characters and then attempts to parse that text as JSON. Comparisons and assertions cover only the saved observation. Use `exists` when clients require a field even though its value changes between runs.

Confirm the meaning of important business values separately. Fields can stay present and pass assertions even if, for example, the server switches from IANA time zone names to aliases or changes its sort order.

For a client that now reads the weekday, add this assertion to `expect`. Set it to `false` to check a rollback to the old version.

```json
{"id": "convert-tokyo", "path": "source.day_of_week", "exists": true}
```

Use either `exists` or `equals` per field assertion. A field with value `null` is present. Use dot-separated paths and zero-based array indices consisting of ASCII digits with no leading zeros. A failed or denied call, a missing result, a missing parent container or an invalid index cannot satisfy `exists: false`.

#### Check the fields your client reads

By default, `path` selects a field in the JSON parsed from the returned text. Use `"source": "text"` to make this explicit. Set `"source": "structured"` to check the candidate's MCP `structuredContent` object instead. Each source requires its own assertion. For a client that reads both results from time server `2026.11.18`, use this `expectations.json` file.

```json
{
  "version": 1,
  "expect": [
    {"id": "convert-tokyo", "source": "text", "path": "time_difference", "equals": "+9.0h"},
    {"id": "convert-tokyo", "source": "structured", "path": "time_difference", "equals": "+9.0h"},
    {"id": "convert-tokyo", "source": "structured", "path": "later_occurrence", "exists": true}
  ]
}
```

Both values must match even if the old and new versions return the same wrong offset. The last assertion passes when `later_occurrence` is present with value `null`. Omit the structured assertions for text-only tools. A missing or invalid structured object, a failed call or a denial fails a structured assertion, even for `exists: false`. There is no fallback to text.

Use `source` only with a field path and `equals` or `exists`. You can add `contains` to check the original text and `decision` to check the proxy decision in the same item. The ignore lists only affect version comparisons. They never disable an assertion. On failure, inspect `source` and `path` in `observations.expectation_failures`. A failed value check exits `1` even when the comparison alone would return `0` or `2`.

In the [live upgrade and rollback comparison](interop.md#compare-upgrades-and-rollbacks-with-the-same-catalog), both upstreams report the same handshake version and catalog. Reusing old observations causes the weekday assertion to identify the missing path.

<a id="核对观测使用的策略和目录"></a>

#### Verify the policy and catalog behind an observation

Before switching to a candidate policy, capture each side with the same call list. The proxy starts the upstream in that policy's `workspace`. Use absolute paths for upstream scripts.

```text
agent-immunity-probe --record-evidence --policy original.json --calls calls.json --output artifacts/old.json -- PREVIOUS_COMMAND
agent-immunity-probe --record-evidence --policy candidate.json --calls calls.json --output artifacts/new.json -- CANDIDATE_COMMAND
agent-immunity-drill --require-evidence --policy original.json --candidate-policy candidate.json --old-catalog artifacts/catalog-before.json --new-catalog artifacts/catalog-after.json --old-observations artifacts/old.json --new-observations artifacts/new.json --expect expectations.json --json
```

`--record-evidence` initializes the session and finishes listing its tools before making calls in the same session. The handshake and pagination share a deadline. At startup, the proxy checks the digest of the policy it actually loads. A change between the two policy reads stops the proxy. The digest includes the resolved workspace and allowed roots. Moving the policy to another machine or changing where relative paths resolve may require fresh observations.

`--require-evidence` requires candidate observations and checks each supplied proxy observation. The old observation must match the original policy and old catalog. The new observation must match the candidate policy and new catalog. Both sides use the original policy if no candidate is supplied. When both evidence records match, the drill also checks call IDs, order, tool names and arguments. For a migration test that intentionally changes the inputs, run separate single-version assertions.

| Status in `observations.evidence.old` or `new` | How to interpret it |
| --- | --- |
| `matched` | Check `scope`. `proxy_visible` checks the effective policy and the catalog visible through the proxy. `direct` checks only direct upstream tool names and input declarations. It cannot satisfy strict evidence or decision-code assertions. |
| `missing` | Ordinary offline comparison still accepts the older format. Strict mode fails. Capture again with `--record-evidence`. |
| `invalid` / `mismatch` | The evidence is malformed or disagrees with the inputs. The drill fails even without strict mode. |

The proxy hides tools and rewrites input declarations, so a proxied observation cannot reconstruct the original catalog. To check the upstream catalog separately, capture directly by omitting `--policy`, then run a separate drill without `--require-evidence`. Both modes ignore catalog documentation annotations and preserve array order.

The report records the capture client, SDK, negotiated protocol and the upstream's self-reported name and version. The digests are unsigned. They cannot authenticate the upstream program, establish the observation time or prove that a file was never modified. Old observations can still match if both versions expose the same catalog to an unchanged policy. Keep the build version, trusted run records and original observations, and verify the installed upstream independently.

<a id="7-副作用验收可自动化"></a>

### 7. Verify side effects

A policy denial before dispatch prevents that request from reaching the upstream. A rejected result after execution can follow a completed write. Run the fixed calls **through the proxy**, take filesystem snapshots before and after the session, and verify the decisions and observed changes separately.

Include one call whose policy decision should be a denial, such as a write outside the allowed workspace, and a **positive control** that should succeed, such as a write inside the workspace. First confirm that the snapshot detects the allowed write. Otherwise, an empty difference gives no evidence about the denied one.

```text
agent-immunity-probe --calls side-calls.json --policy POLICY.json \
  --watch TEST_DIRECTORY --watch WORKSPACE \
  --output artifacts/obs-side.json -- CANDIDATE_COMMAND
```

Use a dedicated test directory containing both the workspace and the target of the out-of-scope test write. Watch this enclosing directory as well to observe changes outside the workspace. Write reports outside all watched roots.

The default `mode=metadata` compares file size and modification time. To detect a same-size rewrite with a restored modification time, add `--watch-content` before `--`. This reads regular files under all `--watch` roots and compares SHA-256 digests (`mode=sha256`). Snapshot differences omit contents and digests. Call arguments, upstream results and paths may still contain sensitive data.

Each snapshot scans at most 2,000 entries per root, counting subdirectories. Content mode reads at most 8 MiB per file and 64 MiB per root per snapshot. If a limit is exceeded, a link or special file is encountered, a read fails or a file changes during the scan, the probe sets `truncated=true` in `effects`. `incomplete.before` or `incomplete.after` identifies the affected scan within that run. The difference lists for that root are cleared. An inaccessible watched root or a root that is itself a link causes capture to fail.

When comparing two versions, both `agent-immunity-drill` and `agent-immunity upgrade` check the snapshots supplied for both sides. A truncated snapshot yields exit `1`. `observations.expectation_failures` identifies the old or new observation and its watched root. If both sides are truncated, both are listed. Snapshot completeness is checked even when no forbidden path is configured. `forbid_effects` applies only to the candidate.

Use ordinary local directories with trusted paths and no concurrent writers. Avoid links, mount points and virtual filesystems. Snapshots do not provide atomic isolation.

Use the expectations file to specify the required decision and the paths that must never appear in the observed differences.

```json
{"version": 1,
 "forbid_effects": ["escaped-by-probe.txt"],
 "expect": [
   {"id": "escape", "decision": "ARGUMENTS_DENIED"},
   {"id": "inside", "decision": "PASS"},
   {"id": "version", "decision": "PASS"}]}
```

```text
agent-immunity-drill \
  --policy POLICY.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --new-observations artifacts/obs-side.json \
  --expect side-expectations.json
```

A nonempty `forbid_effects` requires actual `--watch` snapshots. Missing snapshots, malformed change lists and truncated snapshots fail acceptance. Each snapshot entry must carry `truncated`. Recapture an entry missing that marker. Forbidden paths are relative to each watched root and matched case-sensitively. Forward slashes, backslashes and `./` are normalized. Absolute paths and `..` are invalid. Two snapshots show differences visible at their endpoints. They cannot prove an intermediate write never happened. Verify the watch scope and business state separately.

Supplying only `--new-observations` runs **single-version assertions** on the candidate's current behavior. It produces no before-and-after comparison.

A wrong decision code, an observed forbidden path or an incomplete snapshot yields exit `1`. A decision changing from denied to allowed is also an error because it is a security regression.

For network side effects, use a local receiver and count requests. The probe's filesystem snapshots do not capture network traffic.

The proxy's production `--audit` option writes decision codes to JSONL so you can check offline which calls were denied. Audit records do not observe files, and a `--watch` snapshot alone cannot establish the source of a decision. See the [audit guide](audit.md).

<a id="8-记录与回滚"></a>

### 8. Record the outcome and verify rollback

Keep the two upstream versions, both catalog snapshots, the drill report, the business acceptance output and the results of testing the rollback. After rollback, reconnect and **rerun the business checks**. Restoring files alone does not establish that runtime state was restored.

<a id="接入-ci"></a>

## Integrate with CI

Run these examples in a downstream project with the candidate wheel installed. Supply `policy.json`, the catalog snapshots and observations under `fixtures/`, and `expectations.json`. Give each job a fresh report directory so a previous report cannot be mistaken for the current run.

```yaml
- name: Check the upstream catalog against the local policy
  shell: bash
  run: |
    agent-immunity-drill \
      --policy policy.json \
      --old-catalog fixtures/catalog-before.json \
      --new-catalog fixtures/catalog-after.json \
      --output artifacts/catalog-report.json --json
```

The first job detects changes to tools and their input declarations. To catch a changed result with an identical catalog, replay both observations collected in step 6 with the same business calls. The following job also checks the catalogs and policy, so it can serve as the upgrade job on its own.

```yaml
- name: Check observed results and business assertions
  shell: bash
  run: |
    agent-immunity-drill \
      --policy policy.json \
      --old-catalog fixtures/catalog-before.json \
      --new-catalog fixtures/catalog-after.json \
      --old-observations fixtures/obs-before.json \
      --new-observations fixtures/obs-after.json \
      --expect expectations.json \
      --output artifacts/behavior-report.json --json
```

For live capture in CI, install the `interop` extra from the wheel or source distribution and use `agent-immunity upgrade` with both pinned upstreams, as in the opening example. The offline drill and live upgrade commands use the same exit codes.

| Exit code | Meaning and CI action |
| --- | --- |
| `0` | The checks supplied for this run passed. With catalogs alone, `not_measured` lists the uncovered business behavior. |
| `2` | Changes need review. Keep this run's report and inspect sources and paths in `changes` before merging. |
| `1` | Execution or acceptance failed. Look in `observations.expectation_failures` for business assertion failures. If an input was missing, read stderr from this run. A current report may not exist. |

<a id="实测记录"></a>

## Recorded results

The November 21, 2026 comparison ran on local Linux (WSL2) with Python 3.14.4. Each upstream version was installed from PyPI in its own virtual environment. `interop.capture_catalog` captured the real `tools/list` responses for the step 5 comparison. The snapshots are in `tests/fixtures/upgrade/` and the regression tests are in `tests/test_upgrade_drill.py`.

| Upgrade | Catalog changes | Observation changes | Policy checks | Drill verdict |
| --- | --- | --- | --- | --- |
| 2025.8.4 → 2025.9.25 | Identical tools and parameters | Added `source.day_of_week` and `target.day_of_week` | Both `pass` | `review` (exit `2`) |
| 2025.9.25 → 2026.11.18 | Added `get_time_ago`. Required parameters for `convert_time` fell from three to one. `get_current_time` now has none. | Added `later_occurrence` and began returning `structuredContent` | Both `pass`, with `hidden_tools` increasing from 1 to 2 | `review` (exit `2`) |

**Both policy checks passed in each comparison.** In the first comparison, the catalogs were identical and only the observation comparison detected the two new fields.

Both business assertions held across all three versions. `time_difference` equaled `"+9.0h"`, and the returned text contained `T18:00:00+09:00`. See `tests/fixtures/upgrade/` and `tests/test_observation_diff.py` for the inputs and regression tests.

The environment mattered. `mcp-server-time 2025.8.4` raises `ImportError` under `mcp 2.3.0`. It imports the old name `McpError`, renamed `MCPError` in 2.x. Pin the baseline capture environment to `mcp 1.30.0`. Starting the original server for step 2 exposes this kind of SDK incompatibility before the upgrade. The step 3 policy check reads the saved catalog offline.

<a id="已知覆盖不到的变化"></a>

## Coverage limits

Catalogs describe inputs. Observations can reveal added or removed fields and changes in type or value. These checks leave the following cases outside their scope.

- A field still passes assertions but its meaning changes, for example through time zone aliases, sort order or a different unit conversion.
- An upstream starts using a new default after relaxing a constraint. The catalog shows that the field became optional. Evaluate the selected default using representative calls.
- A tool changes its behavior for an unchanged parameter value that none of the fixed calls exercise.
- An upstream registers tools dynamically or offers the same capability under a different name.
- Network activity occurs outside the filesystem watched in step 7. Use a local receiver to count requests.
- An operation makes and reverses a change before returning. Before-and-after snapshots show only the final difference.
