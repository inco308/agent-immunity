# Test a local MCP integration

Use a separate Python 3.12 environment. The SDK and Inspector checks run local processes and loopback receivers. The proxy itself needs only Python 3.10+.

## Install and run

Activate an empty virtual environment in the checkout. Put Node 24.22.1 on `PATH`. These commands use MCP Python SDK 1.30.0 and Inspector 2.14.0 from the lock files.

```sh
python -m pip install --require-hashes -r interop/requirements.lock
npm ci --prefix interop --ignore-scripts --no-audit --no-fund
python -X utf8 interop/run_e2e.py
python -X utf8 -m unittest interop.test_capture_catalog interop.test_llm_harness interop.test_business_eval interop.test_equal_inputs
```

In PowerShell use `npm.cmd` if the shell blocks `npm.ps1`. Pass `--node ABSOLUTE_PATH` to `run_e2e.py` to select another installation of the pinned version.

The [Inspector runner](../interop/run_e2e.py) uses private client storage and a persistent `mcpdo` connection. It runs a read, write, readback and delivery through the proxy. It also checks refusals, cancellation, timeout, reconnection and startup protection. Inspect `artifacts/interop/report.json` and `status-report.md`. Keep raw paths and reports private.

The gateway supports a subset of MCP `2025-06-18` over stdio. A direct SDK connection can negotiate a different protocol. The SDK test server also limits destinations independently. A rejection by the server is not a gateway denial.

## Equal-input replay

Run this check in a Git checkout so it can record the tested revision. `python -X utf8 -m interop.check_equal_inputs` sends the [same calls](../interop/equal_input_cases.json) directly and through the proxy in separate sessions. Check the upstream journal, output file and delivery on each side. Some scripted totals are intentionally wrong. Equal effects show that the gateway preserved the call, even when the supplied total was wrong.

## Verify two versions of the time server

In PowerShell, create separate environments for `mcp-server-time` 2025.8.4 and 2025.9.25. Keep the checkout environment active for the [upgrade command](upgrade-checklist.md#check-two-versions-with-one-command).

```powershell
$timePython = @{}
foreach ($slot in 'previous', 'candidate') {
    $envDir = Join-Path $env:TEMP ("time-" + [guid]::NewGuid())
    py -3.12 -m venv $envDir
    if ($LASTEXITCODE) { throw "Cannot create $slot environment" }
    $python = Join-Path $envDir 'Scripts/python.exe'
    & $python -m pip install --only-binary=:all: --require-hashes -r "pilot/codex_time/$slot.lock"
    if ($LASTEXITCODE) { throw "Cannot install $slot" }
    & $python -I interop/check_time_compat.py
    if ($LASTEXITCODE) { throw "Compatibility check failed for $slot" }
    $timePython[$slot] = $python
}
$previous = $timePython['previous']
$candidate = $timePython['candidate']
```

Both versions should convert UTC 09:00 to Tokyo 18:00. The [pilot policy](../pilot/codex_time/policy.json) allows one conversion per session and hides `get_current_time`. The next conversion should return `TRANSITION_DENIED`. [Codex host setup](codex-time-pilot.md)

### Compare upgrades and rollbacks with the same catalog

```powershell
& $previous -I -B interop/check_time_upgrade.py --previous $previous --candidate $candidate
```

The script checks the installed package versions, captures catalogs, repeats the baseline, upgrades and rolls back. The catalog comparison passes. The live comparison needs review for two new weekday fields. Reusing a baseline observation where a weekday is required fails the assertion. The summary passes only when the expected verdicts match. Server-reported handshake versions alone cannot identify these builds.

### Compare read-only filesystem server versions

From the checkout environment, install the two pinned Node servers and run the comparison.

```sh
npm ci --prefix interop/filesystem --ignore-scripts --no-audit --no-fund
python -I -B interop/check_filesystem_upgrade.py
```

This tests one read from versions 2.2.0 and 2.4.2. Check the visible tool, text, structured result and watched directory. No writes or hidden tools are exercised by this comparison.

### Read public and private files with the same server

`python -X utf8 -m interop.check_filesystem_roots` uses the same installation and the [directory policy](../interop/filesystem/roots/policy.json). It checks that text from a marked directory is protected and unrelated public data remains usable. It covers sequential single-file reads. Multiple-file reads and network publication need separate tests.
