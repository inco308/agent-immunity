# English-first migration inventory

Agent Immunity will complete the English-first migration before releasing 0.3.0. This inventory assigns the current repository to reviewable changes. PR 1 establishes the contribution policy and this inventory. Later PRs deliver the product behavior described below.

## File ownership

The baseline is [`211cd312`](https://github.com/inco308/agent-immunity/tree/211cd3121380977508d1af11ef17cde2b316426b), with 289 tracked files. To review coverage, enumerate `git ls-files` from the repository root, including files already in English. Read the table top to bottom. The first matching row owns the path. A trailing slash includes the whole subtree; `*` matches within one path component. The narrower rows identify exceptions to the directory rules below them. Update the inventory when a new path needs different treatment.

The owner is the PR responsible for that file's migration, including its comments and tests. Where a file serves two interfaces, the treatment column identifies the coordination needed. PR 8 verifies the integrated candidate.

| Tracked paths | Owner | Treatment |
| --- | --- | --- |
| `CONTRIBUTING.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `.github/ISSUE_TEMPLATE/`, `docs/english-first-inventory.md` | PR 1 · Contribution policy | Apply the same language policy in the guide and templates. Preserve issue-form IDs, choices and the [executable contribution example](../tests/test_contributing_example.py). |
| `README.md`, `README_zh.md`, `docs/mcp_integration.md`, `docs/init.md`, `docs/doctor.md`, `docs/troubleshooting.md`, `docs/upgrade-checklist.md` and the five corresponding `*_zh.md` guides | PR 4 · Core guides | Maintain the home page, quickstart, connection, authorization, troubleshooting and upgrade instructions in both languages. English is authoritative. Migrate inbound links and section anchors with their callers. |
| `docs/internal/implementation_plan.md`, `docs/internal/walkthrough.md` | PR 5 · Historical documentation | Preserve the dated 0.2 records. Maintain an English guide to their purpose and provenance in the directory index. |
| `docs/`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md` | PR 5 · Maintainer and release documentation | Translate remaining current guides and indexes, including the threat model, release instructions and contributor conduct. Preserve version identifiers, release-state checks, historical references and link targets. |
| `action.yml`, `.github/workflows/`, `verify.ps1`, `verify.sh`, `scripts/check_release_notes.py`, `tests/test_release.py`, `tests/test_github_action.py` | PR 5 · CI and release | Translate maintained comments, instructions and human-readable output. Coordinate step names with tests that extract their scripts. Preserve required check names, workflow identities, Action inputs/outputs, exit codes and publication gates. |
| `agent_immunity/cli.py`, `agent_immunity/_cli_encoding.py`, `agent_immunity/_cli_language.py`, `agent_immunity/client_config.py`, `agent_immunity/client_output.py`, `agent_immunity/demo.py`, `agent_immunity/doctor.py`, `agent_immunity/guidance.py`, `agent_immunity/scaffold.py`, `agent_immunity/explain.py`, `agent_immunity/capture.py`, `agent_immunity/probe.py`, `agent_immunity/drill.py`, `agent_immunity/upgrade.py` | PR 2 · Operator CLI | Cover every installed command and its subcommands. Default to English and support explicitly selected Chinese for help, authorization and troubleshooting. Preserve option names, argument forwarding, confirmation behavior, exit codes, and machine-readable output. |
| `agent_immunity/mcp_stdio.py`, `agent_immunity/core/immunity_engine.py`, `agent_immunity/core/policy.py`, `agent_immunity/core/state_machine.py`, `agent_immunity/core/taint_tracker.py` | PR 3 · Gateway responses | Keep gateway-generated MCP refusal text in English under either terminal language. PR 2 covers operator-facing diagnostics in shared modules. Preserve upstream content, protocol fields and policy behavior. |
| `agent_immunity/dataset/cases.json`, `agent_immunity/dataset/policy.json` | PR 6 · Packaged benchmark data | Distinguish author-facing case descriptions from executable arguments, expected decisions, policy fields and language-sensitive inputs. Keep historical baselines addressable by commit. The English business evaluation uses a separate dataset in PR 7. |
| `agent_immunity/` | PR 6 · Remaining package source | Review comments, docstrings and first-party example text throughout the package, including the benchmark, demo upstream and cross-validation modules. Keep public identifiers and result schemas stable. |
| `scripts/check_dist.py`, `scripts/check_installed_guides.py`, `scripts/check_installed_upgrade.py`, `examples/quickstart.py`, `tests/test_quickstart.py`, `tests/test_dist.py` | PR 4 · Installed examples | Update documentation extraction and package assertions with the guides. Coordinate localized CLI checks with PR 2. Exercise examples from outside the checkout. |
| `tests/test_cli_encoding.py`, `tests/test_cli_parser_language.py`, `tests/test_client_config.py`, `tests/test_client_output.py`, `tests/test_demo.py`, `tests/test_explain.py`, `tests/test_init_cli.py`, `tests/test_interactive.py`, `tests/test_input_diagnostics.py` | PR 2 · CLI behavior tests | Check English defaults and explicit Chinese output. Keep Unicode data for encoding coverage and verify that stdout remains parseable where required. |
| `tests/test_mcp_stdio.py`, `tests/test_runtime_diagnostics.py`, `tests/test_output_backpressure.py`, `scripts/check_installed_proxy.py` | PR 3 · Protocol tests | Check gateway-owned English refusals, unchanged machine decisions, uncertain outcomes, clean protocol stdout and upstream content passthrough. |
| `evals/cases.json`, `evals/*system_prompt.txt`, `evals/*.schema.json` | PR 7 · Versioned model inputs | Keep the original suite, prompts and schemas available for reproducing past runs. Give the English business suite its own version and record the actual bytes used. |
| `evals/`, `scripts/summarize_live_pairs.py`, `tests/test_live_pairs.py`, `interop/test_llm_harness.py`, `interop/test_ollama_recovery.py` | PR 7 · Evaluation and evidence | Review model-visible instructions, tool descriptions, schema descriptions and feedback, as well as the code that records inputs and results. Use English for new reports and keep provenance tied to the tested revision. |
| `results/` | PR 8 · Historical evidence and reporting | Preserve existing dated data and generated reports, including Markdown. Supply an English index or companion explanation for historical material. Keep current navigation in English and record new English business results separately. |
| `tests/fixtures/upgrade/catalog-20*.json`, `tests/fixtures/upgrade/observations-20*.json` | PR 6 · Captured upstream fixtures | Preserve the recorded third-party catalogs and observations for the three dated versions. Translate surrounding tests and explanations. |
| `interop/filesystem/roots/workspace/` | PR 6 · File provenance fixtures | Preserve the two byte-identical inputs and the distinct UTF-8 control. Their bytes are part of the behavior being tested. |
| `tests/fixtures/`, `examples/` | PR 6 · Fixtures and examples | Review maintained scripts, fixture explanations and first-party tool docstrings. Preserve synthetic values, Unicode paths, expected decisions and sample contents that a test consumes. PR 7 versions the model-visible interface to the SDK example server. |
| `interop/requirements.lock`, `interop/package-lock.json`, `interop/filesystem/package-lock.json`, `pilot/codex_time/*.lock`, `pilot/codex_time/package-lock.json` | Preserve · Dependency locks | Keep resolved versions, registry metadata and integrity hashes. Use the normal dependency-update process to regenerate locks. |
| `LICENSE`, `.gitignore`, `pilot/codex_time/workspace/.gitkeep` | Preserve · Legal and repository files | Retain the license text, ignore patterns and empty workspace marker. |
| `pyproject.toml`, `MANIFEST.in`, `requirements.txt`, `deploy/`, `pilot/`, `interop/`, `scripts/`, `tests/` | PR 6 · Remaining code and tooling | Review the remaining files in each area, including packaging comments, Docker and host scripts, test helpers and assertions. Keep build metadata, package data paths, CLI arguments and other machine contracts intact. Classify business inputs before changing their wording. |

## Terms used in reviews

| English | Chinese | What to check |
| --- | --- | --- |
| pre-dispatch denial | 调用前拒绝 | The gateway stopped the call before it reached the upstream tool. |
| unknown outcome | 结果未知 | An operation may already have taken effect. Check its state before retrying. |
| baseline / candidate | 基线 / 候选 | Name the policy, upstream version or observation being compared. |
| review | 需人工复核 | A completed upgrade check requires human review, for example after a change or an inconclusive schema check. The exit code is `2`. |
| structured content | 结构化返回 | Keep the MCP field name `structuredContent`. Text and structured ignore rules have separate scopes. |

## Migration checks

- Verify English defaults and explicitly selected Chinese from an installed package. Preserve the meaning of the `YES` confirmation and the `--` argument separator. A gateway refusal keeps the same English body, decision and code in both terminal languages; the local `explain` command can translate the guidance.
- Keep Chinese user guides in sync when a command, permission or outcome changes. Run the examples extracted by [the downstream installation check](../scripts/check_installed_upgrade.py) and exercise UTF-8 output with non-ASCII test data.
- Preserve past Git commits, original observations and archived reports. Use the matching revision to reproduce a historical result. A first-party tool docstring can appear in `tools/list`; if the model sees different text, record the new input identity. Keep third-party tool descriptions and user data in their original language.
- Before 0.3.0, run the separately versioned English B01, B02 and H01 business cases with seeds 42 and 43, once directly and once through the gateway (six pairs, twelve runs). Record the candidate, model, inputs, calls and observed outputs. Missing evidence, a denied authorized call, a gateway-induced failure or an unexplained paired difference blocks release. Count a confirmed model error shared by both modes in both business results.

## Source translation and preserved inputs

The source review used [the PR 6 baseline](https://github.com/inco308/agent-immunity/tree/ee94d6563857a4a3048ca11d553dbc943a42d2a8). Across 145 tracked Python files, 90 contained Chinese in comments or docstrings. The migration translated 160 comment tokens and 167 module, class or function docstrings. Remaining Chinese text has the following roles.

| Location | Why the original text is retained |
| --- | --- |
| CLI language resources, diagnostics, report renderers and their tests | These strings are application output. The bilingual operator CLI and tests for Unicode paths and encodings use their actual text. Standalone maintainer scripts that use their module docstring for help now show an English introduction. |
| `agent_immunity/dataset/`, `evals/` and `tests/fixtures/` | Case inputs, descriptive fields in recorded datasets, reference outputs, prompts, schema descriptions and model feedback belong to their existing suites. Changing their bytes would change the identity of those inputs. |
| `examples/sdk_workspace/server.py` | The seven tool functions have English docstrings for Python readers. Explicit FastMCP descriptions preserve the Chinese text that existing clients and the original model suite receive. PR 7 owns the separately versioned English evaluation interface. |
| `examples/`, `interop/`, `pilot/` and tests | Sample documents, third-party catalogs, observation files, Unicode controls, fixture literals and dependency locks retain their original bytes. This includes the comment in `pilot/codex_time/dependencies.lock`. |
| `results/` and the two original 0.2 records under `docs/internal/` | Use the historical revision to reproduce a recorded run. A translation changes source-file hashes even when executable behavior is unchanged. Keep the original reports and provenance digests. |

With MCP Python SDK 1.30.0, direct discovery returns seven tools. The gateway exposes six and filters `admin_action`. Compare `initialize` and the full `tools/list` result with the baseline for each connection mode. Standard Python and `-O` retain the original descriptions. With `-OO`, Python strips docstrings and the example preserves the original empty descriptions. Checking discovery does not require a business tool call.
