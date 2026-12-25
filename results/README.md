# Verification records

Each report describes one revision and workload. The [December 12 business review](llm/2026-12-12/README.md) blocked that candidate under `business-en-v1`. For a new candidate, use the [current release checklist](../docs/release-checklist.md). A model completing a task and a proxy enforcing permissions are different observations.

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

## Replay historical results offline

In a full clone, run these commands from the root. They compare recorded trials without contacting models. New output stays in `artifacts/`. The Ollama comparison reads historical runner source with Git and checks the recorded digest before parsing it.

```sh
python -m evals.compare_redaction_fix --after-dir results/llm/2026-11-12 --output-dir artifacts/replay/nov12
python -m evals.compare_ollama_recovery --after results/llm/2026-11-14/ollama.json --output-dir artifacts/replay/nov14
python -m evals.replay_redaction_regressions --output artifacts/replay/regressions.json
```

### Archived traces

The [November 14 development run](llm/2026-11-14/README.md) and [November 21 transport comparison](llm/2026-11-21/README.md) link to their original JSON at commit `329fa977285616b6b05c55d8ebf5b5d9d7918d9f`. None is required by the commands above. Restore the three files in a separate directory and verify their original Git bytes against [archive.sha256](archive.sha256).

```sh
git -c core.autocrlf=false archive -o traces.zip 329fa977285616b6b05c55d8ebf5b5d9d7918d9f results/llm/2026-11-14/development-run.json results/llm/2026-11-21/dsh-native-afters.json results/llm/2026-11-21/dsh-native-baseline.json
python -m zipfile -e traces.zip artifacts/traces
cd artifacts/traces
sha256sum -c ../../results/archive.sha256
```

On Windows, use `Get-FileHash -Algorithm SHA256` for each extracted file or run the checksum command in Git Bash. Keep new raw traces outside the repository until reviewed for secrets and reproducibility.
