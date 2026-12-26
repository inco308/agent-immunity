<a name="变更记录"></a>

# Changelog

Agent Immunity follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/). The project is experimental throughout 0.x. Use the implementation, tests and threat model to determine its guarantees. [Release procedure](docs/releasing.md)

## [Unreleased]

- Failed field comparisons include `expected_type` and `actual_type` alongside the existing previews. A type mismatch also names both types in the terminal. The demo now labels its temporary directory explicitly. The `sandbox` key stays available in JSON.

- Upgrade checks can [assert structured result fields](docs/upgrade-checklist.md#check-the-fields-your-client-reads) with `"source": "structured"` and `equals` or `exists`. Existing assertions still read text by default. Failed field checks identify the result source and path in both the offline drill and the one-command upgrade.

- Business review and release approval now require [at least one passing pair per model and case](docs/llm-evaluation.md#review-a-frozen-candidate). Two shared errors for the same model and case block the review with exit `1`. Reports list the affected cases in `uncovered_cases`.
- The optional [business diagnostic](docs/llm-evaluation.md#diagnose-execution-and-task-completion) reports gateway execution, original model tasks and workflows with trusted order arithmetic separately. Run `python -m interop.assess_business` from a checkout. It exits `1` if a check fails or a review is blocked and cannot issue release approval.
- Business review now checks read, write and delivery order and rejects extra writes. [Equal-input replay](docs/interop.md#equal-input-replay) runs in CI. The [release workflow](docs/releasing.md#sign-the-business-decision) requires a signed decision for the exact tested commit.
- English business evaluation v3 removes SDK session IDs and local write paths from planner feedback while retaining the full receipts for review. A separate [order planning control](docs/llm-evaluation.md#compare-order-planning-with-trusted-arithmetic) measures selection and delivery with controller-calculated amounts. The original tasks still determine release readiness.
- The [English business review of `d24a7bb`](results/llm/2026-12-12/README.md) records a blocked release decision and the evidence for three unresolved Qwen pairs. The [verification archive](results/README.md) indexes the original reports. This documentation update leaves the tested code and inputs unchanged.
- [Business retries](docs/llm-evaluation.md#replace-an-interrupted-pair) and control reviews now accept equivalent timeout spellings such as `240` and `240.0`. A different duration still fails verification. The original evidence and its digests are preserved.
- `evals.run_live` now defaults to the versioned English business suite. Select `--suite legacy` for the previous evaluation. The [candidate review](docs/llm-evaluation.md#review-a-frozen-candidate) checks separate Qwen and Codex batches, their actual artifacts and any paired retries.
- Source comments and Python docstrings now use English, including the help introductions derived from them in maintainer scripts. The SDK example preserves the original tool descriptions used in existing evaluations. See the [source migration inventory](docs/english-first-inventory.md#source-translation-and-preserved-inputs).
- Maintainer guides, CI instructions and release diagnostics are available in English. The release notes check recognizes both English and Chinese draft markers.
- The core user guides cover setup, authorization, troubleshooting and upstream upgrades in English and Simplified Chinese. The English guides retain the original section links.
- Gateway-generated MCP refusals and protocol errors use English in both terminal languages. Clients can read the existing decision codes and outcome fields. Chinese troubleshooting guidance is available through `agent-immunity --lang zh explain CODE`.
- The operator CLI defaults to English. Prefix a command with `--lang zh` for Chinese help, authorization prompts and diagnostics. The switch preserves decision codes, exit codes, upstream arguments and MCP responses.
- Issues, PRs and reviews are welcome in English or Chinese. Before merge, the author or a maintainer supplies an English PR title and summary. New commit subjects use English. [Migration inventory](docs/english-first-inventory.md)

The following commitments remain open on the [product roadmap](docs/product-roadmap.md):

- A written support matrix and deprecation policy. The package declares `requires-python = ">=3.10"` and CI records which versions it tests.
- An independent external security review. Current security findings come from the maintainers' tests.
- Reproducible builds. The project does not guarantee byte-identical wheels across build environments.

<a name="030---待发布"></a>

## [0.3.0] - Pending release

To verify this version, run `python -m pip install .` from its source checkout and follow the [candidate release checklist](docs/release-checklist.md).

<a name="新增"></a>

### Added

- Read tools can use `sensitive_text_roots` to track whole text blocks from specified directories. Policy comparison reports a reduction in scope. Existing policy behavior and evidence digests remain compatible when this option is absent. [Architecture](docs/architecture.md)
- `agent-immunity upgrade` checks two trusted upstream versions in one command and verifies both sets of observations against the actual call list. The loader rejects duplicate JSON keys and invalid IDs. Doctor recognizes the standard 2020-12 dialect at the input schema root and checks supported constraints. [Upgrade checklist](docs/upgrade-checklist.md)
- Observation assertions now support `exists`. Time-server fixtures cover upgrades, rollbacks and mismatched observations. [Upgrade assertions](docs/upgrade-checklist.md) · [Interoperability](docs/interop.md)
- `probe --record-evidence` and `drill --require-evidence` match observations to the effective policy and session-visible catalog. Probing cannot overwrite the policy or call list.
- Upgrade comparisons report top-level parameter enum changes. `agent-immunity-probe --watch-content` adds SHA-256 checks to file metadata comparison. Incomplete snapshots fail acceptance.
- The upgrade drill catches missing monitoring evidence, duplicate call IDs and failed conditions within a combined assertion. The release workflow rechecks the annotated tag object before creating the GitHub Release.
- `--candidate-policy` compares permissions, upstream compatibility and client-visible inputs for the original and proposed policies. The drill handles boolean field schemas and reports changes to additional-property constraints.
- `agent-immunity explain CODE` and `agent-immunity-check --tool NAME` distinguish startup failure, a lost connection before initialization, policy-hidden tools and tools missing from a catalog. [Troubleshooting](docs/troubleshooting.md)
- `agent-immunity config` generates client launch settings offline from a policy, catalog and upstream command. Doctor and policy drafting distinguish missing files, directories supplied as files and access failures. Doctor's text output includes the hidden-tool count.
- The [read-only quickstart](examples/quickstart.py) reads a fixture through a local proxy and generates client settings offline. Distribution checks run it in two fresh install environments.
- The official Python SDK verifies protection at startup across two independent sessions. Installed-package checks cover handshake, environment filtering, an initial denied write, a subsequent allowed write and the upstream journal.
- The release build requires finalized notes and verifies their digest before creating the GitHub Release.
- `--protect-env NAME` loads known protection values at startup. Python hosts can supply `protected_values`. Each new session needs its own values.
- `--stress` checks long-session limits. Ollama validation retains a sanitized report for eight scenarios, two seeds and two modes.
- Added 26 paired decisions and a session profiling script. Repeated checks reuse cached credential variants within a session. Variants beyond the cache budget are recomputed as needed.
- Dedicated credential tools can opt into whole-block tracking with `init --sensitive-text TOOL` or `sensitive_text`. The default remains off. Policy comparison flags removal of this protection.
- The simulation counts scenarios by category. Thirteen multi-step MCP workflows verify tool calls, file state, local HTTP receipts and allowed actions following a denial.
- Checks against two pinned versions of a time server verify tool visibility, conversions and denial behavior with both generated and pilot policies.
- `agent-immunity init --interactive` prompts for capabilities and boundaries tool by tool. The default still produces an unapproved draft.
- Permission errors keep `POLICY_INVALID` and, when possible, identify the tool and policy field and give a corrective hint.
- `agent-immunity init --catalog catalog.json --output draft.json` generates a draft offline with tool names, simple parameter types and required fields. Repeat `--tool` to select tools. The command grants no capabilities by default and preserves existing output files. [Policy drafting](docs/init.md)
- `agent-immunity-check` (also `python -m agent_immunity.doctor`) compares local inputs with the upstream `tools/list` catalog offline. Findings include tool and field names and diagnostic codes. They omit argument values, commands and paths. Exit codes are `0` for pass, `1` for errors and `2` for review. [Policy checks](docs/doctor.md)
- The wheel includes `agent-immunity-capture`. Its implementation lives in `agent_immunity/capture.py` and the repository retains `interop.capture_catalog` for compatibility. Capture requires the optional `interop` extra, pinned to `mcp==1.30.0`. A missing SDK produces an install hint and exits `2`. Core runtime dependencies remain empty.
- `agent-immunity-drill` compares two upstream catalogs and supports `--expect` assertions. It can report changes that pass both individual doctor checks, such as a required parameter becoming optional.
- `agent-immunity-probe` records fixed inputs against each upstream. The drill compares the observations and assertions. `--watch DIR` records created, modified and removed files between session snapshots. Origin policy checks cover allowed network destinations. The probe does not capture traffic. [Upgrade checklist](docs/upgrade-checklist.md)
- Optional `--audit` writes an append-only local JSONL decision log with tool names, codes and success flags. It omits arguments, results and user goals. The default limits are 8 MiB (`--audit-max-bytes`) and 100000 records (`--audit-max-records`). Audit write failures close the session. [Audit format and limits](docs/audit.md)
- Credential checks normalize and inspect supported encodings of complete objects within bounded decoding limits. The checker also detects a known credential spanning two argument values.
- The versioned `pilot/codex_time` pilot uses the same launch arguments for project configuration and native Codex CLI registration. It activates and reads back each upstream version, verifies the preflight and three lifecycle stages, and tests rollback. [Codex pilot](docs/codex-time-pilot.md)
- `agent-immunity demo` (also `python -X utf8 -m agent_immunity.demo`) runs six fixed calls through a real proxy and upstream in a temporary workspace without additional dependencies. The upstream journal and snapshots verify the denied calls were never dispatched.
- The reusable GitHub Action `Agent Immunity Policy Check` checks a policy and upstream catalog offline. With `previous-catalog`, it invokes the drill to compare versions. The Action performs no proxied calls. [Action definition](action.yml)
- Added the English-first README, a Chinese README, contribution and conduct guides, and issue and PR templates.
- The tag-driven `release` workflow builds, verifies, publishes to PyPI, then creates a GitHub Release. It checks version declarations against the changelog and attests the release files. [Release guide](docs/releasing.md)
- A dedicated writer enforces `--output-timeout` per complete client frame (default five seconds). A stalled client causes session shutdown and upstream cleanup. A write completing is not proof that the client received the frame.
- The `--audit` target must stay outside tool-writable roots, including resolved symlink paths, to protect decision records.
- Added a [least-privilege Linux container deployment](docs/container-deployment.md), with the image, build-context generator, policy, acceptance script and CI job under `deploy/container/` and `.github/workflows/`.
- CI added mypy and Bandit gates (medium severity and above). Ruff and coverage initially reported without blocking; Ruff now gates the whole repository. Tool pins and configuration keep the rules independent of runner-specific settings.
- The release gate verifies that `refs/tags/$RELEASE_TAG` is an annotated tag for the checked-out commit, including manual reruns. A same-named branch cannot satisfy the gate.
- Enabled GitHub private vulnerability reporting and documented the private channel and best-effort response window. [Security policy](SECURITY.md)
- `agent-immunity-check --baseline FILE` compares tools, capabilities, roots, origins, execution allowlists, checked fields, parameter requirements, state transitions and applicable limits. It also flags a retained tool losing a capability declaration. Removing a required parameter may expand access. Removing only an optional parameter or a tool does not itself trigger review. Root matching accounts for directory ancestry, and the checker compares path and URL scopes for fields checked in both policies, including compute-only tools. Review findings exit `2`. `comparison.scope` and `comparison.not_compared` record the limits of the comparison; a policy load failure gives `comparison.status = "not_compared"`. [Policy comparisons](docs/doctor.md)
- The GitHub Action's `baseline` input compares policies in a PR. The summary names the comparison scope and exclusions and includes `capabilities`, `role` and `count`. `baseline-fail-on` defaults to `review` independently of `fail-on`. Use separate steps for `baseline` and `previous-catalog`. The summary escapes ASCII punctuation when rendering untrusted identifiers in GFM tables. [Action guide](docs/github-action.md)
- An unsupported integer policy `version` raises `UnsupportedPolicyVersion` with code `POLICY_VERSION_UNSUPPORTED`. Version checking precedes interpretation of that format's permissions. The proxy exits `2` before starting the upstream.

<a name="变更"></a>

### Changed

- Policy loading consistently raises `PolicyError`. `POLICY_INVALID` identifies the relevant field or tool without disclosing configured values.
- `pyproject.toml` declares the `agent-immunity-check`, `agent-immunity-demo`, `agent-immunity-capture`, `agent-immunity-probe` and `agent-immunity-drill` entry points. The sdist permits the `agent_immunity.egg-info/requires.txt` metadata used for optional dependencies.
- `agent-immunity` dispatches subcommands, including `demo` and `proxy`, through `agent_immunity.cli`. The 0.2 form `agent-immunity --policy ... -- COMMAND` and direct `python -m agent_immunity.mcp_stdio` remain supported.
- CI expanded from Python 3.10 and 3.12 to all five versions from 3.10 through 3.14 on Ubuntu, Windows and macOS. POSIX jobs run `verify.sh`. The core runtime continues to use the standard library.
- The live model evaluator supports native dsh on POSIX and records the actual transport. The snapshots in `results/llm/` apply to the tested model configurations.
- The English README is primary and `README_zh.md` remains available. Public positioning now distinguishes the project from [related tools](docs/competitive-landscape.md).
- Documentation includes the known-limitations matrix and states which credential representations the implementation covers.

<a name="修复"></a>

### Fixed

- Both strict offline comparisons and one-command upgrades now exit `1` on a truncated old or new file snapshot, identifying the affected observation. Forbidden-path assertions still apply only to the new version.
- Help output works in legacy-encoded pipes. Upgrade diagnostics identify the affected policy option. The proxy inherits the probe timeout and reports nested timeouts distinctly.
- Archive checks verify the Python version constraint and optional SDK dependency, as well as installed help output under a legacy pipe encoding.
- Short normalized credentials (four to seven characters) have bounded percent-decoding coverage. Invalid UTF-8 remains distinguishable from a genuine replacement character.
- Credential checks cover original substrings before and after supported decoding, including cases involving adjacent Unicode combining characters.
- The GitHub Action isolates its checker and JSON parser from modules in the checkout. It writes the report before applying the configured threshold for `review` or `error`.
- Publication verifies main-branch CI on the tagged commit, the remote tag object and an explicit PyPI response confirming the version is absent.
- The demo documents why its file-write and outbound-connection counters remain zero in the fixed scenario. They detect unexpected effects. Denials are counted using the upstream journal, and the adverse-call denominator stays at four even on an early failure.
- The drill locates changes to top-level JSON values and MCP `structuredContent`. `ignore` applies only to text and `ignore_structured` applies to structured output.
- Offline and one-command upgrade checks now share exit codes. Pass is `0`, a completed review is `2`, and failed assertions, missing inputs or report write failures are `1`. The downstream CI examples run the installed commands.
- Credential inspection now uses bounded, overlapping windows for long argument values. Compressed results that exceed the supported inspection budget fail closed.
- Follow-up regression tests cover legibility checks, character-code runs, hex windows, concatenated compressed streams and Base64 alignment so incomplete inspection cannot silently disable other supported checks.
- When an enqueued `tools/call` loses its outcome after disconnect, timeout, cancellation or protocol error, the proxy includes `data.agent_immunity = {"outcome":"unknown","automatic_retry":false}` and directs the caller to check the actual state. A frame that never entered the upstream queue does not receive that marker.
- Fully redacted placeholders no longer become tracked credentials. Supported forms include `[REDACTED]`, `[MASKED]`, `[FILTERED]` and `[REMOVED]` and their angle-bracket equivalents, after trimming and case folding. Partial masks, affixes and invisible characters do not gain an exemption. [Fix and retest](docs/redaction-fix.md)
- The upgrade-drill regression suite uses `TemporaryDirectory` and `addCleanup` on Python 3.10, which lacks `TestCase.enterContext`.
- Incomplete bounded decompression now returns `UNVERIFIED_PAYLOAD` and stops dispatch. A confirmed credential match in the same call still takes precedence with `SENSITIVE_FLOW`. Other argument constraints, such as policy size or nesting depth, continue to use `ARGUMENTS_DENIED`.
- Windows/WSL dsh runs map the audit-results directory with the distribution-to-host semantics of `wslpath`.

<a name="边界与已知问题"></a>

### Boundaries and known issues

- The proxy, policy, upstream executable and its configuration must be trusted. The upstream retains its own file, network, subprocess and environment permissions. [Threat model](SECURITY.md)
- Detection covers a finite set of representations and bounded decoding. It does not establish semantic equivalence across arbitrary transforms.
- `--audit` is an append-only local file without tamper resistance or integrity proof. Identity, roles and durable centralized auditing remain limitations.
- The project has no written support or deprecation policy or reproducible-build guarantee. Build attestations identify the release artifacts produced by GitHub.
- [Migration notes](docs/migration_0_2.md) cover the breaking 0.1 to 0.2 rewrite. There is no separate 0.2 to 0.3.0 migration guide. The public API and internals can still change during 0.x. Review steps 3–5 of the migration guide before upgrading.

## [0.2.0] - 2026-11-14

This experimental rewrite covers commits `2d4f834..8b73e3d` and was never published to PyPI. Reconnect older integrations using the [migration guide](docs/migration_0_2.md).

<a name="新增-1"></a>

### Added

- Explicit local JSON policies register tool names, top-level parameter types and required fields, and reject extra fields. An unregistered tool is denied by default. Its name cannot grant permissions.
- A real MCP stdio proxy implements the supported `2025-06-18` subset, including initialization, `tools/list`, `tools/call`, `ping` and selected notifications.
- The `begin`/`complete`/`abort` lifecycle commits state only on tool success. Denial, tool error, exception, timeout and cancellation have separate handling. An uncertain outcome closes the session.
- File tools check configured roots, network tools check HTTP(S) origins and execution tools require an exact allowlisted argument object.
- The tracker extracts a bounded set of credential types from results and records untrusted source separately from sensitivity.
- Official Inspector and independent MCP SDK interoperability tests run end to end. A manual CI workflow exercises real-model planning with independent checks for side effects.
- Published evidence from three real-model backends and used a verified 4B model in CI.

<a name="变更-1"></a>

### Changed

- Removed simulated kernel events, synthetic PCAP and mock model baselines. Public claims now follow the code, tests and threat model.
- The proxy implements a fixed stdio subset. SSE and transparent compatibility are outside its scope.

<a name="修复-1"></a>

### Fixed

- Fixed Windows symlink-loop handling during non-strict path resolution.
- Corrected Ollama structured tool arguments and task recovery following a denial.

<a name="边界与已知问题-1"></a>

### Boundaries and known issues

- The proxy, policy and upstream are trusted components. The project provides no operating-system sandbox. [Threat model](SECURITY.md)
- Cancellation and timeout close the session with an uncertain outcome. Neither proves that the upstream did nothing.

## [0.1.0] - 2026-09-22

The first open-source version (`0ac0570..f1e4c71`) included bilingual documentation. It was never published to PyPI. Its goal-derived authorization, simulated tool registry and synthetic traces were removed in 0.2.

Neither 0.1.0 nor 0.2.0 had a Git release tag. Their links identify commit ranges.

[Unreleased]: https://github.com/inco308/agent-immunity/compare/8b73e3d...HEAD
[0.2.0]: https://github.com/inco308/agent-immunity/compare/2d4f834...8b73e3d
[0.1.0]: https://github.com/inco308/agent-immunity/compare/0ac0570...f1e4c71

<!-- Add the 0.3.0 Release link and update the Unreleased comparison base after verifying the published files. -->
