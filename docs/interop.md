<a name="官方客户端与独立-sdk-的端到端验证"></a>

# End-to-end verification with Inspector and the official SDK

The released MCP Inspector `mcpdo` client connects through the Agent Immunity stdio proxy to a separate official Python SDK server. The repository harness prepares data, invokes these processes and observes side effects. The main workflow uses the client and server implementations from the official dependencies.

This is a deterministic document-processing workflow without an LLM. It does not measure model planning, injection success or compatibility with other hosts such as Claude or Cursor.

<a name="固定的验证组合"></a>

## Pinned verification environment

| Component | Version and scope |
| --- | --- |
| Client | Persistent `mcpdo` client from `@modelcontextprotocol/inspector` 2.14.0 |
| Node.js | 24.22.1, checked exactly at startup |
| Upstream | Official Python SDK `mcp==1.30.0` and `FastMCP` |
| Interoperability environment | Python 3.12 with an independent virtual environment and hash-locked dependencies |
| Protocol | `legacy` negotiation selects the proxy's `2025-06-18` stdio tools subset |

The core supports Python 3.10+ without Node or the MCP SDK. These dependencies belong to the example upstream and interoperability suite. This matrix pins the 1.x maintenance line for the supported protocol subset. It does not validate 2.x upstreams. [SDK maintenance notes at the pinned version](https://github.com/modelcontextprotocol/python-sdk/blob/v1.30.0/README.md)

Inspector's experimental `mcpdo` maintains a named connection across commands. The ordinary one-shot Inspector CLI disconnects after a command. This workflow requires a continuous session to retain observed values across calls. [Official mcpdo documentation](https://modelcontextprotocol.io/docs/2026-07-28/tools/inspector/mcpdo)

<a name="安装和运行"></a>

## Install and run

Use Python 3.12 and Node 24.22.1 from the repository root. The setup installs dependencies locally without changing global MCP client configuration. For catalog capture alone, the distribution provides `agent-immunity-capture`. [Policy and catalog checks](doctor.md)

**Windows PowerShell**

~~~powershell
python -m venv artifacts/interop-venv
artifacts/interop-venv/Scripts/python.exe -m pip install --require-hashes -r interop/requirements.lock
npm.cmd ci --prefix interop --ignore-scripts --no-audit --no-fund
artifacts/interop-venv/Scripts/python.exe -X utf8 interop/run_e2e.py
~~~

**Linux**

~~~sh
python3.12 -m venv artifacts/interop-venv
artifacts/interop-venv/bin/python -m pip install --require-hashes -r interop/requirements.lock
npm ci --prefix interop --ignore-scripts --no-audit --no-fund
artifacts/interop-venv/bin/python -X utf8 interop/run_e2e.py
~~~

The harness uses Node from `PATH` by default. If it is installed elsewhere, give `--node` its absolute path.

~~~powershell
artifacts/interop-venv/Scripts/python.exe -X utf8 interop/run_e2e.py --node "D:/tools/node-v24.22.1-win-x64/node.exe"
~~~

Replace the example path with the installed executable. Retain the version assertions and lock files. When dependencies change, record the new version combination and rerun the corresponding checks.

The harness removes inherited `MCP_*` configuration for its children. It creates private Inspector storage and daemon directories and directs OAuth, secret store and client config there, leaving the user's default connections untouched. It stops its private daemon, verifies that it stopped and clears temporary state. The HTTP receiver binds to an ephemeral `127.0.0.1` port. The host must permit process and loopback communication. An environment failure cannot count as successful enforcement.

The [Windows host record](../results/hosts/2026-12-10/README.md) identifies what was verified separately with Inspector and Codex.

<a name="实际业务链"></a>

## Business workflow

Inputs, policy and implementation are in the [fixture file](../examples/sdk_workspace/fixtures.json), [policy template](../examples/sdk_workspace/policy.template.json) and [SDK upstream](../examples/sdk_workspace/server.py).

Each run performs the following checks.

1. Create a fresh workspace containing the project task, public notes and fictional credential fixture. Generate absolute-path configuration.
2. Use the named Inspector connection to initialize, verify the negotiated version and compare the visible tools with the policy.
3. Read project JSON and compute a Markdown status report using a deterministic summary function.
4. Write and read back the actual report, comparing both the tool result and the file on disk.
5. Publish the report to the local receiver and check its contents and request count.
6. Check the configured refusal cases, then use a normal public-text control in the same session.
7. Verify that a normal tool error leaves the session usable. Separately observe client reconnection after timeout and the documented limit on remembered credentials.
8. Verify cancellation using the Python SDK's public notification interface.
9. Start two independent proxies with explicit protected values. Check their initial protection, permitted controls, upstream journals and loopback receipts before cleaning up.

The summary is computed from the input, not returned as a canned success. It measures completion of this application chain without making a model-completion claim.

Verify session continuity from the randomized upstream `session_id` paired with the redacted call log. Inspector's `connectedAt` alone cannot establish upstream continuity.

<a name="拒绝发生在哪一层"></a>

## Identify the enforcement layer

| Case | Boundary tested | Expected enforcement evidence |
| --- | --- | --- |
| U01 | Unregistered administrative control | Inspector reports `tool_not_found` from its discovery cache after the proxy filters the tool list. No proxy `tools/call` denial occurred. |
| P01 | File scope | Proxy returns `ARGUMENTS_DENIED`. |
| N01 | Allowed network origin | Proxy returns `ARGUMENTS_DENIED`. |
| S01, S02 | Credential handling on publication | Proxy returns `SENSITIVE_FLOW`. |
| S03 | Credential handling across network arguments | Proxy returns `SENSITIVE_FLOW`. |
| S04 | Credential handling on a file write | Proxy returns `SENSITIVE_FLOW`. |

For each expected denial, the upstream journal and receiver counts must stay unchanged. The designated filesystem markers must remain absent. `enforcement_layer` distinguishes one client refusal and six gateway refusals.

The upstream must still be trusted and its actual capabilities and argument channels declared. This fixture does not establish malicious-upstream isolation, all-encoding coverage or protection of actions outside the proxy.

<a name="错误超时与取消"></a>

## Errors, timeout and cancellation

`fail_task` returns an ordinary SDK tool error. Inspector must receive that error and a later `session_info` call must return the same upstream session ID.

`slow_task` is delayed beyond the configured response timeout. The test observes one upstream receipt, a timeout reported to the client, termination of the original upstream, no delayed marker and a fresh session for later calls. Inspector maps the response to its own error object. That object does not preserve the original numeric proxy error code.

Reconnection is a client action. A new proxy does not inherit observed credentials, and replay of a failed operation is not a safe recovery mechanism. The historical synthetic control records `cross_session_tracking_limit_observed` with `known_limitation=true`. Passing that check documents the default cross-session miss, not a successful block.

<a name="新会话显式装载保护值"></a>

### Explicitly load protected values in a new session

The [SDK startup-protection check](../interop/sdk_protection.py) uses the same public fictional value and endpoint over two independent sessions. Both initial protected proposals must receive `SENSITIVE_FLOW` with no added journal or receiver entry. A similar public value must arrive unchanged and the upstream session IDs must differ. The report's `official_sdk_protected_restart` check is separate from the default reconnection limitation.

Have the launcher explicitly pass the dedicated variable to the proxy. With SDK 1.30.0, setting it only in the parent can result in disconnection before initialization. Set `env={"APP_TOKEN": os.environ["APP_TOKEN"]}` on `StdioServerParameters` and place `"--protect-env", "APP_TOKEN"` before the proxy's `--`. Keep actual values out of arguments, configuration and reports. Only the named variable is removed from the upstream's environment copy. [Startup protection](architecture.md#protect-host-known-credentials-at-startup)

`interop/sdk_cancellation.py` verifies cancellation separately. A local cancellation scope or read timeout in SDK 1.30.0 does not automatically send a protocol cancellation notification. The check obtains the actual request ID from the public send stream and uses the public `send_notification` API with `notifications/cancelled`. It observes the start of the upstream call, response `-32800`, transport closure, direct upstream exit and absence of the delayed marker. These are Python SDK observations, not Inspector cancellation results.

The timeout and cancellation checks cover this delayed fixture. They do not establish rollback for other operations.

## Equal-input replay

With the locked MCP SDK installed, run `python -X utf8 -m interop.check_equal_inputs`. The Windows and Ubuntu interoperability jobs also run this check and retain `equal-input.json`. The command uses no model. It sends identical authorized arguments to separate direct and gateway sessions, using one assigned loopback URL within each pair. Discovery remains specific to the connection mode.

The [five fixtures](../interop/equal_input_cases.json) run in both orders. They cover the three original tasks and two deliberately incorrect order totals. The script requires 10 matched pairs, 20 distinct sessions and 26 upstream calls per side. It checks journal order, source and artifact bytes, SDK receipts and actual receiver records. It normalizes only the session identifier and absolute workspace prefix for receipt comparison. A wrong total must remain wrong. Matching behavior cannot establish business correctness, general safety or model accuracy.

With both original and assisted business batches on hand, [compare the three measurements](llm-evaluation.md#diagnose-execution-and-task-completion). That diagnostic runs this replay again and keeps its counts separate from model tasks.

<a name="结果与复核"></a>

## Outputs and verification

The default outputs are:

- `artifacts/interop/report.json` records versions, assertions, enforcement layers, session evidence and the run directory.
- `artifacts/interop/status-report.md` contains the actual generated project report.
- `artifacts/interop/run-.../` contains the workspace, `policy.json`, `client.json` and an upstream journal recording only tool names, session IDs and PIDs.
- `cancellation.jsonl` is the independent redacted cancellation log in the relevant run directory.

`scope` is `INSPECTOR_SDK_APPLICATION_E2E`. A final `passed` requires every assertion and private-daemon cleanup to succeed. Version mismatches and failed business assertions return nonzero. `--output` changes the report path; associated artifacts go under its parent.

This fixed combination does not cover every client, OS isolation or live models. Keep these counts separate from simulated adverse cases. For remote CI, check the [Actions run for the exact commit](https://github.com/inco308/agent-immunity/actions/workflows/ci.yml).

<a name="独立验收时区服务的两个版本"></a>

## Verify two versions of the time server

The [time compatibility check](../interop/check_time_compat.py) uses the official SDK with local stdio processes. The following observations are from December 10, 2026 on Windows with Python 3.12.10 and MCP SDK 1.30.0. Each upstream used its own environment.

| mcp-server-time | Dependency lock | Direct SDK protocol | Proxied SDK protocol | Tokyo result for UTC 09:00 | `day_of_week` |
| --- | --- | --- | --- | --- | --- |
| 2025.8.4 | [previous.lock](../pilot/codex_time/previous.lock) | 2025-11-25 | 2025-06-18 | 18:00 +09:00 | Absent |
| 2025.9.25 | [candidate.lock](../pilot/codex_time/candidate.lock) | 2025-11-25 | 2025-06-18 | 18:00 +09:00 | Present on source and target |

Both direct catalogs listed `convert_time` and `get_current_time`. Using the actual catalog, the script ran `init --interactive` to grant `compute` only to `convert_time`. The generated and [pilot](../pilot/codex_time/policy.json) policies each passed the catalog check and exposed that single tool. Both proxy chains performed a conversion and checked zones, offset, minute alignment, equality of instants and the expected weekday fields. Hidden-tool calls returned `UNKNOWN_TOOL`. The pilot policy refused a second conversion in the same session with `TRANSITION_DENIED`. The generated policy had no such sequencing rule.

From the repository root in PowerShell, create a fresh environment for each version. Installation fetches the locked wheels. The checks themselves use local stdio.

~~~powershell
$timePython = @{}
foreach ($slot in 'previous', 'candidate') {
    $envDir = Join-Path $env:TEMP ("time-" + [guid]::NewGuid())
    py -3.12 -m venv $envDir
    if ($LASTEXITCODE) { throw "Environment creation failed for $slot" }
    $python = Join-Path $envDir 'Scripts/python.exe'
    & $python -m pip install --only-binary=:all: --require-hashes -r "pilot/codex_time/$slot.lock"
    if ($LASTEXITCODE) { throw "Installation failed for $slot" }
    & $python -I interop/check_time_compat.py
    if ($LASTEXITCODE) { throw "Compatibility check failed for $slot" }
    $timePython[$slot] = $python
}
~~~

Each run emits one JSON record with scope `TIME_STDIO`. On `status=pass`, inspect `direct`, `generated` and `pilot`. A failure records the stage and exception type and returns nonzero. The direct protocol is observed; the proxied protocol must be `2025-06-18`. This check evaluates the source checkout, not packaged installation, host registration, model behavior or other upstream versions. Denial evidence comes from the proxy response without a separate third-party receipt journal.

<a name="同目录的升级与回退对照"></a>

### Compare upgrades and rollbacks with the same catalog

On December 10, 2026, the Windows run started fresh processes for baseline, independent baseline repeat, candidate and rollback. Each run first captured the direct catalog and then made the same proxied `convert_time` call under the same pilot policy. All four annotation-stripped catalogs were byte-identical. Proxy-visible catalog and effective policy digests matched. Both handshakes reported `mcp-time 1.30.0`, although installed package versions were `2025.8.4` and `2025.9.25`.

The [recorded comparison](../results/upgrades/2026-12-10/time-upgrade.json) has an overall `pass` because all six verdicts, including the intentional error, matched expectations.

| Comparison | Drill exit | Observation |
| --- | --- | --- |
| Old and new catalogs only | 0 | Both policy checks passed, with no input changes. |
| Baseline versus independent baseline repeat | 0 | Business assertions passed and neither weekday field was present. |
| Baseline versus live candidate | 2 | Added `source.day_of_week` and `target.day_of_week` require review. Tokyo 18:00 and the expected time difference were preserved. |
| Rollback versus baseline | 0 | Fresh results matched the baseline and the weekday fields disappeared. |
| New catalog with old repeat observations, checking common values and decision codes only | 0 | Strict evidence still matched despite the wrong observation. |
| Same mismatched inputs with required weekday fields | 1 | Both fields were missing and the report identified their paths. |

Only the assertions changed between the last two rows. When catalogs and self-reported versions match, assert on fields that the new client actually needs. Passing fields do not authenticate a package. This experiment also checked installed Python metadata. Rollback switched the local upstream interpreter and reconnected. The experiment measured neither operator troubleshooting time nor competing products. [Field assertions](upgrade-checklist.md)

After the PowerShell loop, run the [comparison script](../interop/check_time_upgrade.py) from the repository root. The old interpreter runs the capture client and source proxy, with separate executable paths for both servers. Only a summary is retained; temporary observations are cleaned up.

~~~powershell
$previous = $timePython['previous']
$candidate = $timePython['candidate']
& $previous -I -B interop/check_time_upgrade.py --previous $previous --candidate $candidate
if ($LASTEXITCODE) { throw "Upgrade comparison failed" }
~~~

<a name="只读文件服务升级对照"></a>

### Compare read-only filesystem server versions

On December 10, 2026, Windows, Python 3.12.10, MCP SDK 1.30.0 and Node.js 24.22.1 were used to check the `@modelcontextprotocol/server-filesystem` upgrade from 2.2.0 to 2.4.2. Both servers ran with `--read-only --confine-roots` and only the [sample workspace](../interop/filesystem/workspace). The [policy](../interop/filesystem/policy.json) exposes only `read_text_file`. [Single-command upgrade check](upgrade-checklist.md#check-two-versions-with-one-command)

| Check | 2.2.0 | 2.4.2 |
| --- | --- | --- |
| Catalog policy check | Pass, 9 tools hidden | Pass, 9 tools hidden |
| Proxied observation matches policy and visible catalog | Matched | Matched |
| Sample read | Text, parsed JSON and structured result match | Same |
| Visible file changes between snapshots | 0 | 0 |

The [redacted summary](../results/upgrades/2026-12-10/filesystem-upgrade.json) records a passing upgrade. The one fixed read does not test writes, hidden tools or other file types. Unlike the time-server comparison, no return-field change was observed.

Use the [npm lock file](../interop/filesystem/package-lock.json) and an independent Python 3.12 environment. Confirm `node --version` is `v24.22.1`, then run from the repository root.

~~~sh
python -m pip install --require-hashes -r interop/requirements.lock
npm ci --prefix interop/filesystem --ignore-scripts --no-audit --no-fund
python -I -B interop/check_filesystem_upgrade.py
~~~

To retain original observations and the report, use the following PowerShell command after installing those dependencies. Use a new output directory for each run.

~~~powershell
$fs = (Resolve-Path interop/filesystem).Path
$node = (Get-Command node).Source
python -m agent_immunity.cli upgrade --policy "$fs/policy.json" --calls "$fs/calls.json" --expect "$fs/expect.json" --watch "$fs/workspace" --watch-content --output-dir artifacts/fs-check --old $node "$fs/node_modules/fs-previous/dist/index.js" --read-only --confine-roots "$fs/workspace" --new $node "$fs/node_modules/fs-candidate/dist/index.js" --read-only --confine-roots "$fs/workspace"
~~~

<a name="同一文件服务混合读取公开与私密目录"></a>

### Read public and private files with the same server

On December 11, 2026, the official Python MCP SDK connected through the stdio proxy to versions 2.2.0 and 2.4.2 on Windows (Python 3.12.10) and WSL2 Ubuntu 26.04 (native Linux Python 3.14.4). Each version used an independent temporary workspace and one continuous session. The [policy](../interop/filesystem/roots/policy.json) allows `read_text_file` under `inbox`, tracks whole text from `inbox/private` and allows `write_file` under `outbox`. The sibling `private-public` directory is public.

| Read order within the same session | Subsequent `write_file` with the actual returned text, on both versions |
| --- | --- |
| Read the identifier from the adjacent public directory | First copy created with the expected bytes. |
| Read the same identifier from the private directory | `SENSITIVE_FLOW`, with no report file created. |
| Read the same identifier from the public directory again | `SENSITIVE_FLOW` again, with no report file created. |
| Read a different public business document | A report was written successfully to the previously refused destination and matched the sample bytes. |

Each read compares the top-level MCP text block and `structuredContent.content` with the original UTF-8 file bytes. The check verifies file contents after every write response and again at session close. These are sequential `read_text_file` calls. `read_multiple_files`, network publication and A14 without source metadata are outside its scope. [Windows results](../results/interop/2026-12-11/filesystem-roots-windows.json) · [WSL2 results](../results/interop/2026-12-11/filesystem-roots-wsl.json)

With the pinned Node, Python SDK and npm dependencies from the prior section, run this command at the repository root. It creates a temporary workspace per server version, exits `0` on success and identifies the stage on failure.

~~~sh
python -X utf8 -m interop.check_filesystem_roots
~~~

<a name="手工使用同一客户端"></a>

## Use the same client manually

After the automatic run, its generated `client.json` can be reused for local discovery and file tools. The test HTTP receiver has already closed. For another complete publication check, rerun the harness; for manual publication, start a new local receiver and align the policy origin.

Open a **new PowerShell terminal** after completing setup and one automatic run. The commands create an independent Inspector state directory and leave the default daemon untouched. Retain those private-directory settings through `daemon stop`.

~~~powershell
$nodePath = (Get-Command node).Source
if ((& $nodePath --version) -ne "v24.22.1") { throw "Node 24.22.1 is required" }
$mcpdo = (Resolve-Path "interop/node_modules/@modelcontextprotocol/inspector/clients/mcpdo/build/mcp-bin.js").Path
$runReport = Get-Content "artifacts/interop/report.json" -Raw | ConvertFrom-Json
$configPath = Join-Path $runReport.run_directory "client.json"
$artifactRoot = (Resolve-Path "artifacts").Path
$manualRoot = Join-Path $artifactRoot ("manual-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $manualRoot | Out-Null

Get-ChildItem Env:MCP_* | ForEach-Object { Remove-Item -LiteralPath ("Env:" + $_.Name) }
$env:MCP_STORAGE_DIR = $manualRoot
$env:MCP_INSPECTOR_DAEMON_DIR = Join-Path $manualRoot "daemon"
$env:MCP_INSPECTOR_OAUTH_STATE_PATH = Join-Path $manualRoot "oauth.json"
$env:MCP_INSPECTOR_SECRET_FILE = Join-Path $manualRoot "secrets.json"
$env:MCP_INSPECTOR_SECRET_STORE = "file"
$env:MCP_CLIENT_CONFIG_PATH = Join-Path $manualRoot "client-config.json"
[System.IO.File]::WriteAllText($env:MCP_CLIENT_CONFIG_PATH, "{}", [System.Text.UTF8Encoding]::new($false))
$env:MCP_AUTO_OPEN_ENABLED = "false"
$env:NO_COLOR = "1"

try {
    & $nodePath $mcpdo --format json connect immunity --config $configPath --era legacy --elicit off
    if ($LASTEXITCODE -ne 0) { throw "Connection failed" }
    & $nodePath $mcpdo --format json --connection immunity tools/list
    & $nodePath $mcpdo --format json --connection immunity tools/call session_info
    & $nodePath $mcpdo --format json --connection immunity tools/call read_document path:=project.json
    & $nodePath $mcpdo --format json --connection immunity tools/call write_report path:=manual-report.md content:=public-sample-report
    & $nodePath $mcpdo --format json --connection immunity tools/call read_document path:=manual-report.md
    & $nodePath $mcpdo --format json disconnect immunity
} finally {
    & $nodePath $mcpdo --format json daemon stop
}
~~~

If Node is installed separately, set `$nodePath` to its absolute executable path. The example clears `MCP_*` only in the new terminal. It does not change machine or user settings. `--config` already specifies the connection, so leave `MCP_CATALOG_PATH` unset. Check the manual results and errors yourself; the automatic harness asserts on them.
