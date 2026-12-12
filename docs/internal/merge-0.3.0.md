<a name="030-候选分支合并说明"></a>

# 0.3.0 readiness branch merge notes

The suggested PR title was “Add MCP upstream upgrade checks and improve local proxy setup and release verification.”

The review compared `release/0.3.0-readiness` with `main`. On 2026-12-10 the remote baseline was `84795e5d02eda0e22e88011cc39c8d519a06e967`. For any subsequent review, verify both revisions and the actual diff before carrying release status forward.

<a name="变更目的"></a>

## Purpose

An upstream can change its results while its input catalog remains identical. Maintainers can use one manifest to compare two trusted versions, check a policy and then compare observed results, gateway decisions and changes in named directories. The separate capture and offline drill commands remain available.

<a name="建议审阅顺序"></a>

## Suggested review order

| Area | Review | Acceptance criterion |
| --- | --- | --- |
| Upstream execution and retries | [Upgrade command](../../agent_immunity/upgrade.py), [drill](../../agent_immunity/drill.py) | A failed catalog preflight prevents business calls. A partially executed run does not retry automatically. Identical failures on both sides must not produce a pass. |
| Evidence quality | [Probe](../../agent_immunity/probe.py), [evidence checks](../../agent_immunity/evidence.py), [CLI regressions](../../tests/test_upgrade_cli.py) | Offline strict mode and the one-command upgrade return `0` on the same complete snapshots when all checks pass. Either truncated snapshot returns `1` and identifies the old or new observation. Forbidden-path assertions apply to the candidate. Digests cannot authenticate an installed upstream or date an observation. |
| Proxy behavior and compatibility | [Client setup](../mcp_integration.md), [policy and tracking](../architecture.md) | Review grant changes, sensitive text sources and values preloaded on reconnect. Only a pre-dispatch refusal prevents forwarding. |
| Maintenance and release | [CI](../../.github/workflows/ci.yml), [release guide](../releasing.md) | Run repository-wide Ruff checks, runtime type checks and the medium/high severity security gate. Verify the version and artifacts before upload. A merge does not require a tag. |

<a name="兼容性与回退"></a>

## Compatibility and rollback

- At review time, `main` already declared `0.3.0`. The candidate notes belonged in the pending version section of the [changelog](../../CHANGELOG.md). The release gate should fail until the notes are finalized.
- The core uses the Python 3.10+ standard library. Building from source requires `setuptools>=77.0.3`. Live capture optionally uses `mcp==1.30.0`. Ordinary offline mode reads older observations. Strict mode requires recaptured proxy evidence when that evidence is absent.
- Call manifests reject duplicate JSON keys, invalid IDs and values that cannot be sent. The upgrade command executes actual calls on both versions. Use independent test data and restrict access to raw reports.
- Keep the previous executable, policy, client configuration and data backup. On rollback, restore the configuration, disconnect the old session, reconnect and repeat acceptance. Restoring an executable cannot undo a previous write or send.

<a name="交给维护者的检查项"></a>

## Maintainer checklist

- [ ] Record the candidate SHA, baseline, platforms, skipped checks and job links in the PR. Follow the [candidate checklist](../release-checklist.md) for both distributions and the bilingual getting-started examples.
- [ ] Compare the [time server](../../results/upgrades/2026-12-10/time-upgrade.json) and [filesystem server](../../results/upgrades/2026-12-10/filesystem-upgrade.json) with their recorded outcomes. The former should flag two added fields and the latter should pass. The [historical model report](../../results/llm/2026-12-10/README.md) applies to its stated revision.
- [ ] Review the cross-platform suite, SDK integration, Codex host and Linux container results. After merge, check the actual `main` push at the merge SHA. The release workflow's automatic CI lookup covers `ci.yml`.
- [ ] Before release, check package ownership, version and tag availability, environment approval and final notes. Update download links and the `Unreleased` comparison base after publication.
