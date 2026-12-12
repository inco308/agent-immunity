<a name="用-github-action-做升级前的目录核对"></a>

# Check for MCP catalog changes with GitHub Actions

Use this composite action in an upgrade PR to check whether a local policy still matches the upstream `tools/list` catalog. It checks tool names, required fields and parameter types. It runs the policy checker (`agent-immunity-check`) or the two-catalog comparison (`agent-immunity-drill`) offline and writes the results to the workflow's step summary.

Reference a trusted revision when reviewing an external project's changes. The action runs installation, checks and report parsing in Python isolated mode so the caller's checkout, `PYTHONPATH` and user site cannot shadow the installed modules. Use a runner with a writable Python installation. A local `uses: ./` from an untrusted PR would execute that PR's own action code.

A passing check covers the policy declarations and the inputs described in the supplied snapshot. The action never starts the upstream server or intercepts live tool calls. For runtime enforcement, run the proxy. [Policy diagnostics](doctor.md) · [Upgrade checklist](upgrade-checklist.md)

<a name="快速开始"></a>

## Add the action to a workflow

```yaml
name: policy-drift
on:
  pull_request:
    paths:
      - "policy.json"
      - "fixtures/catalog-*.json"
permissions:
  contents: read
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - name: Compare the policy and upstream catalogs
        id: check
        uses: inco308/agent-immunity@main
        with:
          policy: policy.json
          previous-catalog: fixtures/catalog-before.json
          catalog: fixtures/catalog-after.json
          fail-on: review
```

The example follows the moving `@main` branch. In a production workflow, pin `uses:` to a reviewed full commit SHA and review rule changes when updating that pin.

With only `policy`, the action checks the local policy. Add `catalog` to check it against one upstream snapshot. Set both `previous-catalog` and `catalog` to compare the pinned and candidate versions. The policy's `workspace` directory must exist on the runner after checkout. An absent workspace produces `POLICY_INVALID`.

<a name="采集两份快照"></a>

## Capture both snapshots

Capture each pinned upstream version in a trusted environment with the official Python SDK (`mcp==1.30.0`). Capture starts the server process. Commit the snapshots so the offline action can use them on PRs that change the policy or a catalog. Each snapshot must contain the complete `tools/list` result. A snapshot with a remaining `nextCursor` triggers `CATALOG_INVALID`. The capture tool removes schema annotations such as descriptions, examples and defaults, so changes to those annotations alone do not produce a difference.

```text
python -m pip install "mcp==1.30.0"
agent-immunity-capture --output fixtures/catalog-before.json -- <pinned-upstream-command>
agent-immunity-capture --output fixtures/catalog-after.json  -- <candidate-upstream-command>
python -m agent_immunity.drill --policy policy.json \
  --old-catalog fixtures/catalog-before.json \
  --new-catalog fixtures/catalog-after.json
```

<a name="输入"></a>

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `policy` | Required | Path to the policy JSON, relative to `working-directory`. |
| `catalog` | Empty | Complete `tools/list` snapshot of the candidate or current upstream version. Omit for a local policy check. |
| `previous-catalog` | Empty | Snapshot of the previously pinned version. Requires `catalog` and selects the two-version comparison. Mutually exclusive with `baseline`. |
| `baseline` | Empty | Previously accepted policy. Flags added tools or capabilities, wider file roots or network origins, new execution allowlist entries, lost path or URL checks, looser parameter or state constraints and raised limits. Removing a read, write, execute or network declaration from a retained tool also requires review because it can disable the corresponding check. Mutually exclusive with `previous-catalog`. |
| `fail-on` | `error` | Lowest report status that fails a job outside baseline mode. Choose `error`, `review` or `never`. |
| `baseline-fail-on` | `review` | Failure threshold for baseline comparisons. The comparison findings have `review` severity, so an `error` threshold alone would allow widened grants through. |
| `python-version` | `3.12` | Python version for the check. The package requires Python 3.10 or newer. |
| `install-from` | `action` | `action` installs from the action checkout specified by `uses:`. With setuptools 77.0.3 or newer and a version of `packaging` that supports SPDX license expressions, pip reuses the local backend with `--no-build-isolation`. Otherwise it builds in isolation and may need index access. `pypi` installs the exact `pypi-version`; verify availability on the selected index first. |
| `pypi-version` | `0.3.0` | Package version requested with `install-from: pypi`. |
| `extra-args` | Empty | Additional CLI arguments from the workflow, such as `--output artifacts/upgrade-drill.json`. Bash splits these on whitespace. Use literal arguments without spaces or glob patterns. |
| `working-directory` | `.` | Directory for the check. Relative policy and catalog paths resolve from here. |

<a name="输出"></a>

## Outputs

| Output | Meaning |
| --- | --- |
| `status` | The report's `pass`, `review` or `error` status. |
| `report` | Absolute path to the JSON report at `${{ runner.temp }}/agent-immunity/report.json`. |
| `findings-count` | Number of `findings` from a policy check or `changes` from a catalog comparison. |

The core package has no runtime dependencies and the action installs it with `--no-deps`. The check step runs one of these commands and exposes results through `steps.check.outputs.*`.

```text
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --json
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --catalog <catalog> --json
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --baseline <baseline> [--catalog <catalog>] --json
python -I -X utf8 -m agent_immunity.drill  --policy <policy> --old-catalog <previous-catalog> --new-catalog <catalog> --json
```

With `baseline`, the step summary also shows the comparison scope and the areas left unexamined. Its findings table includes capabilities, the policy role (`candidate` or `baseline`) and a count. In a drift comparison, tool and field names come from the untrusted upstream catalog. In a policy check, they come from the local policy. The summary escapes ASCII punctuation and renders values outside code spans so GitHub Flavored Markdown displays them as text in their table cells.

<a name="选-fail-on-与读报告"></a>

## Choose a failure threshold and read the report

The CLI exits `0` for a pass, `1` for an error and `2` for review. The action records the CLI exit code, writes the report and summary, then applies the configured threshold. A missing report fails the job even with `never`.

Use the default `error` threshold to stop on a policy that cannot be loaded or whose declared inputs conflict with the target catalog. Choose `review` if maintainers must inspect unsupported schema constraints before merge. For instance, `SCHEMA_REVIEW` can indicate an enum, a combined constraint or a `$ref` that the checker cannot fully compare. Inspect the upstream `inputSchema` to decide whether it is compatible. Use `never` when you want valid reports to be informational.

A policy check reports `schema_version`, `scope`, `status`, `findings`, `hidden_tools` and `registered_tools`. Its scope is `policy` or `policy_and_catalog`. With a catalog, `hidden_tools` counts tools offered upstream but absent from the policy. That count alone is not an error. [Policy diagnostic codes](doctor.md)

| Diagnostic | Meaning |
| --- | --- |
| `POLICY_INVALID` | The policy could not be loaded. Check its JSON, fields, workspace and directories. The diagnostic identifies fields without exposing configuration values. |
| `POLICY_WRITABLE` | The policy file is inside a writable root it declares. |
| `EXEC_ARGUMENTS_INVALID` | An execution allowlist entry fails the policy's own argument checks. |
| `CATALOG_INVALID` | The input is not a complete, unambiguous `tools/list` snapshot. Check duplicate names and outstanding pagination. |
| `TOOL_MISSING` | The snapshot lacks a tool registered in the policy. |
| `REQUIRED_MISMATCH` | The upstream requires a field the policy does not require. |
| `FIELD_NOT_ACCEPTED` | The policy exposes a parameter explicitly forbidden by the upstream. |
| `TYPE_MISMATCH` | The policy permits a type outside the upstream declaration. |
| `SCHEMA_REVIEW` | A constraint needs manual comparison. Its severity is `review`. |

In two-catalog mode, `changes` identifies differences such as `TOOL_ADDED`, `TOOL_REMOVED`, `REQUIRED_STRICTENED`, `REQUIRED_LOOSENED`, `PROPERTY_ADDED`, `PROPERTY_REMOVED` and `TYPE_CHANGED`. The report lists unmeasured behavior under `not_measured`. An upstream can make a parameter optional while the policy still requires it. That produces `REQUIRED_LOOSENED` in a catalog comparison even if each individual policy check passes.

<a name="诚实的边界"></a>

## Limits of the check

- The action checks static declarations. The running proxy handles argument checks and pre-dispatch denials.
- Catalogs describe inputs. To assess units, sort order, the effect of defaults or a change in the output structure, run representative calls and check their results.
- A snapshot describes one point in time. Recapture the catalog after changing the upstream build or when the server registers tools dynamically.
- To verify actual file access, network destinations and child processes, check the running deployment independently. [Upgrade verification](upgrade-checklist.md) · [Architecture and policy](architecture.md)
