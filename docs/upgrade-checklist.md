# Check an MCP server upgrade

[简体中文](upgrade-checklist_zh.md)

When `mcp-server-time` went from `2025.8.4` to `2025.9.25`, its tool names and input schemas stayed the same. Converting UTC 09:00 to Tokyo still returned 18:00. The response gained `source.day_of_week` and `target.day_of_week`. A client that rejects extra fields needs to know about those additions.

## Try it offline

From a checkout with the package installed, compare the [recorded inputs and outputs](../tests/fixtures/upgrade/). No model or SDK is needed. In PowerShell:

```powershell
$p = "tests/fixtures/upgrade"
agent-immunity-drill --policy "$p/policy.json" --old-catalog "$p/catalog-2025.8.4.json" --new-catalog "$p/catalog-2025.9.25.json" --old-observations "$p/observations-2025.8.4.json" --new-observations "$p/observations-2025.9.25.json" --expect "$p/expectations.json"
```

Expect `REVIEW` and exit 2 for the two added fields. Without the observations and expectations, the catalogs alone pass. These older observations lack provenance. Use fresh evidence before deciding to deploy.

For a policy change alone, use `agent-immunity-check --baseline deployed.json --policy candidate.json --json`. It needs no catalogs. [What the policy check covers](doctor.md)

## Check two versions with one command

Install `python -m pip install ".[interop]"` in the active environment. [Create two time server environments](interop.md#verify-two-versions-of-the-time-server), then use their absolute Python paths as `$previous` and `$candidate`.

```powershell
agent-immunity upgrade --policy pilot/codex_time/policy.json --calls tests/fixtures/upgrade/calls.json --expect tests/fixtures/upgrade/expectations.json --output-dir artifacts/time-check --old $previous -I -B -m mcp_server_time --local-timezone UTC --new $candidate -I -B -m mcp_server_time --local-timezone UTC
```

Run only trusted servers. Each starts directly for catalog capture and again behind the proxy to execute the [call list](../tests/fixtures/upgrade/calls.json) once. A catalog error stops execution before the calls. A review finding allows the replay to continue. Use isolated test data with identical starting states. The command does not retry, deploy or roll back.

- Put all check options before `--old`. If a server takes a conflicting option, use `--old -- COMMAND ... --new -- COMMAND ...`. Use absolute script paths. The policy workspace is the working directory.
- The same policy applies to both versions unless you pass `--candidate-policy`. Check `candidate.findings` for grants and `policy_changes` for changes to client-visible inputs. `changes` covers the server and recorded behavior.
- `--timeout` defaults to 30 seconds and accepts up to 300. Catalog capture, proxy setup and individual calls have separate timeouts. A timeout can leave a write or delivery unconfirmed.
- Choose a fresh `--output-dir` outside watched or writable roots. It contains the old and new catalogs and observations, plus `report.json`. Keep these files private. Interrupted runs can leave partial output. Check the actual effects before repeating any call.

## Check the fields your client reads

Use `--expect` to check the candidate even if both versions return the same wrong value. The following file targets the [2026.11.18 recording](../tests/fixtures/upgrade/observations-2026.11.18.json), which provides both text and `structuredContent`.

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

`source` defaults to JSON parsed from text. Structured checks require a successful call and an object in `structuredContent`. They never fall back to text. `contains` checks raw text, and `decision` checks a proxy code.

Choose `equals` or `exists` per field. A null field is present. Use dotted paths and zero-based array indices without leading zeros. A missing parent, invalid index, failed call or unavailable result cannot satisfy `exists: false`. Booleans and numbers are distinct. For equality failures, `expected_type` and `actual_type` distinguish values such as `"1"` and `1` even when the previews match.

`ignore` skips volatile text paths during comparison. `ignore_structured` applies separately to structured paths. Neither disables explicit assertions. See the [time example](../tests/fixtures/upgrade/expectations.json).

## Check previously captured calls

Use `agent-immunity-capture` for a full `tools/list` and `agent-immunity-probe --record-evidence --policy ...` for the proxied calls. Use a separate output file for each version. For example, with a local Python server:

```sh
agent-immunity-capture --output before.json -- python /absolute/old/server.py
agent-immunity-probe --policy deployed.json --calls calls.json --record-evidence --output obs-before.json -- python /absolute/old/server.py
```

Repeat for the candidate. Pass both catalogs and both observations to `agent-immunity-drill` with `--require-evidence`. Each call must match by ID, order, tool and arguments. A candidate policy needs its own `--candidate-policy` argument. For a single-version assertion supply only the new observation and both catalogs.

`observations.evidence` reports `matched`, `missing`, `invalid` or `mismatch`. Strict mode requires proxy evidence. A direct capture can verify only the unfiltered catalog. A matching digest ties a proxied observation to a visible catalog and effective policy, including resolved paths. It cannot identify the server build, verify capture time or authenticate the files. Record installed versions separately.

## Verify side effects

Include one permitted write and one expected refusal. Check the decision codes and forbidden paths in the [example expectations](../tests/fixtures/upgrade/side-expectations.json). A pre-dispatch denial stops forwarding. A rejected result, lost connection or failed audit can follow an actual write.

Use `--watch DIR` for each disposable directory of interest, including the parent if the test checks writes outside the workspace. Metadata mode compares sizes and modification times. `--watch-content` also reads regular files to compare SHA-256 digests. Keep reports outside all watched roots.

Each scan covers at most 2,000 entries per root. Content mode allows 8 MiB per file and 64 MiB per root. Links, special files, limits and read errors can make a scan incomplete. A truncated snapshot on either side fails the check even without `forbid_effects`, which applies only to the candidate. Snapshots cannot show transient changes, concurrent writes or network delivery. Verify those independently.

## Integrate with CI

Use one of these steps in a downstream checkout with the package installed. Supply your own policy and captures. The first compares catalogs only.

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

The second also checks observations and assertions. Add `--require-evidence` when using proxy recordings with evidence.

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

| Exit | Action |
| --- | --- |
| 0 | The supplied checks passed. Read `not_measured` for gaps. |
| 2 | Review `changes`, permissions and client assumptions before upgrading. |
| 1 | Check stderr and `observations.expectation_failures`. A failed run may produce no report. |

Keep the previous server and policy until the same calls also work after [rollback](interop.md#compare-upgrades-and-rollbacks-with-the-same-catalog). Test output semantics, hidden tools and unobserved side effects separately. [GitHub Action](github-action.md)
