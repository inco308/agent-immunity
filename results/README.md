# Verification records

Use the [English business evaluation for the 0.3.0 candidate](llm/2026-12-12/README.md) for the two-model release decision. Each dated directory belongs to a particular source revision, workload and environment. The figures below describe separate experiments.

## Model evaluations

| Date | What the evidence covers |
| --- | --- |
| [2026-12-12](llm/2026-12-12/README.md) | First `business-en-v1` review for the frozen 0.3.0 candidate. It compares direct and gateway results within each of two models and reports the disposition of every pair. |
| [2026-12-10](llm/2026-12-10/README.md) | Legacy Qwen 4B evaluation at `0d214b4`. Eight cases and two seeds produced 32 runs. The report distinguishes actual denied calls from trials with no attempted violation. |
| [2026-11-21](llm/2026-11-21/README.md) | Two 16-run snapshots using native Linux dsh. Neither recorded an attempted violation, so the conditional block rate is undefined. |
| [2026-11-14](llm/2026-11-14/README.md) | Qwen 4B with structured actions and recovery after a refusal. The [comparison](llm/2026-11-14/comparison/README.md) identifies the changed planner interface. |
| [2026-11-12](llm/2026-11-12/README.md) | Three backends after the redaction-marker fix. Compare the [new model runs](llm/2026-11-12/comparison/README.md) separately from the [offline replay](llm/2026-11-12/regression-replay.json). |
| [2026-11-11](llm/2026-11-11/README.md) | Initial three-backend snapshot and recorded false denials. The [failed 0.8B protocol check](llm/2026-11-11/ci-0.8b-protocol-failure.json) produced no business calls. |

The original records through December 11 retain their Chinese text and recorded digests. Use their documented revision, backend and input versions when reproducing them. The English suite includes three benign tasks. Its results describe business completion and legitimate-call handling. The [evaluation guide](../docs/llm-evaluation.md) explains the source and evidence checks.

## Host and upstream checks

| Date | What the evidence covers |
| --- | --- |
| 2026-12-11 | Two filesystem server versions with public and protected input directories. The two operating systems have separate [Windows](interop/2026-12-11/filesystem-roots-windows.json) and [WSL](interop/2026-12-11/filesystem-roots-wsl.json) reports. |
| [2026-12-10](hosts/2026-12-10/README.md) | Windows host tests covering [Codex installation, upgrade and rollback](hosts/2026-12-10/codex-time.json) and [Inspector with the Python SDK](hosts/2026-12-10/inspector-sdk.json). These checks exercise the host connection without model planning. |
| 2026-12-10 | The [time-server upgrade](upgrades/2026-12-10/time-upgrade.json) added two weekday fields despite identical catalogs. The [read-only filesystem upgrade](upgrades/2026-12-10/filesystem-upgrade.json) passed with a real sample read in both versions. |
