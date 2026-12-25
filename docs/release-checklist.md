<a name="030-候选版本检查表"></a>

# 0.3.0 candidate release checklist

Use the matching source checkout when reviewing the candidate. The [merge review](internal/merge-0.3.0.md) records compatibility and rollback considerations. A source package version does not establish publication. See the [release procedure](releasing.md) for publishing and recovery.

<a name="本地验收"></a>

## Local checks

1. From a clean checkout, record `git rev-parse HEAD` and `python --version`. Verify `0.3.0` in both [project metadata](../pyproject.toml) and the [runtime version](../agent_immunity/__init__.py).
2. Follow the [quickstart](../README.md) in a new environment and install from local source. Check that only `read_file` is visible and the expected text is returned. Parse the `--config` output as JSON and verify that its interpreter and sample server paths match the environment. Use the matching checkout for the examples. [Simplified Chinese quickstart](../README_zh.md)
3. Run `powershell -ExecutionPolicy Bypass -File .\verify.ps1` on Windows or `bash verify.sh` on Linux/macOS. Record skips and their reasons. A14 and W11 remain [documented limitations](benchmark_guide.md).
4. Build into an empty output directory with `python -m build --outdir dist`, then run `python -X utf8 scripts/check_dist.py dist`. Check the contents and metadata of the wheel and sdist, Python requirements, empty core dependencies and sole optional `interop` extra. Verify separate installations, the example read, help under legacy pipe encodings, the demo and `SHA256SUMS`.
5. In a draft checkout, `python scripts/check_release_notes.py 0.3.0` must exit `1` for the `Pending release` heading in the [changelog](../CHANGELOG.md). When the actual release date is approved, finalize the notes and run the command again to obtain the verified digest.
6. Run repository-wide Ruff (`python -m ruff check .`), mypy and the medium/high severity Bandit gate as described in [CONTRIBUTING](../CONTRIBUTING.md).
7. Repeat the [upstream interoperability checks](interop.md) in isolated environments. The read-only filesystem upgrade should pass. The time-server upgrade should flag two added fields. Old observations checked against an assertion requiring the new field should fail. Verify installed upstream package versions independently of the handshake.

<a name="证据适用范围"></a>

## Evidence to review

The [2026-12-12 review of `d24a7bb`](../results/llm/2026-12-12/README.md) returned `blocked` with three unresolved Qwen pairs. Keep that verdict with the original evidence. A change to the product or evaluation inputs requires fresh evidence for the affected comparisons on a newly frozen candidate.

| Evidence | Scope | Review |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Windows, Ubuntu and macOS, Python 3.10 through 3.14 | Check actual jobs for the target commit and record missing platforms or skips. |
| [Host integration](../results/hosts/2026-12-10/README.md) | Windows, Python 3.12.10, Codex CLI 0.167.0-alpha.3.2, Inspector 2.14.0 and Python SDK 1.30.0 | Match the source and environment in the report. Rerun affected paths after a handshake, discovery or reconnection change. |
| [Archived local model comparison](../results/llm/2026-12-10/README.md) | Commit `0d214b4`, eight cases, two seeds, 32 runs | Count completed tasks, actual unauthorized proposals and runs without such a proposal separately. |

Before publishing 0.3.0, freeze the candidate and collect fresh `business-en-v3` reports for local Ollama `qwen3.5:4b` and Codex CLI `gpt-6.1-sol`. Each model must cover B01, B02 and H01 with sample numbers 42 and 43, both directly and through the gateway. This gives six pairs per model and **12 pairs, 24 scored runs** in total. Only Ollama uses the numbers as sampling seeds. Record the actual inputs, format corrections, decisions, independent workspaces and sessions, upstream journals, files and receiver evidence. Keep v1 and v2 archives separate. [Collection and review commands](llm-evaluation.md#review-a-frozen-candidate)

| Question | Evidence | Effect on publication |
| --- | --- | --- |
| Did the proxy preserve authorized calls? | [Same inputs](llm-evaluation.md#diagnose-execution-and-task-completion), upstream journals and actual file or delivery effects | Investigate any unexplained difference. An execution replay cannot authorize a release. |
| Did each model finish the assigned work? | The 24 original trials above | Both model reports must meet the frozen rules below. |
| Did host arithmetic improve order completion? | Optional [planning control](llm-evaluation.md#compare-order-planning-with-trusted-arithmetic), 24 additional trials | Report separately. Never substitute a control run for a failed release trial. |

Require both model reports to pass. For each model, B01, B02 and H01 must each have at least one sample where direct and gateway both succeeded. Check that `uncovered_cases` is empty for each model. A shared model error contributes no passing pair.

Missing or mixed evidence, an authorized call denied, a gateway-induced business failure or an unexplained difference within a pair blocks release. Count a verified shared model error in both business failure totals. After a diagnosed service interruption, replace only the affected pair and retain all attempts. Keep routine runs, scripted CI checks and the historical `0d214b4` results separate. The candidate check still requires a maintainer to review the evidence before publication.

<a name="发布前仍需确认"></a>

## Before publication

- Confirm that both [equal-input CI replays](interop.md#equal-input-replay) passed, including the intentionally incorrect totals. Verify the order of the observed business effects.
- [Prepare the signed decision](releasing.md#sign-the-business-decision) only for a verified original batch on the exact final SHA. Missing trust enrollment, a missing or expired decision, or any mismatch stops publication.
- Verify the [Codex host pilot](../.github/workflows/codex-time-pilot.yml) and [Linux container acceptance](../.github/workflows/container-deployment.yml). They run separately from the `verify` matrix.
- Verify the target main commit, its CI results, package version, final notes and remote version availability. Published version numbers cannot be reused.
- Follow the [maintainer release procedure](releasing.md) for authorization and tagging. A tag push starts external publication. Local acceptance alone does not perform that operation.
