# Contributing to Agent Immunity

For a bug report, include the client and server versions, a small policy, the call you made and the decision you expected. Use fictional paths and values. Report vulnerabilities [privately](SECURITY.md).

Issues and reviews can be in English or Chinese. Use English commit subjects and an English PR title and summary. Update both translations when you change a user guide.

## Local checks

Run from a checkout with Python 3.10 or later. On Windows use `powershell -ExecutionPolicy Bypass -File .\verify.ps1`. On Linux or macOS use `bash verify.sh`.

The script runs the standard-library tests, [fixed cases and local workflows](docs/benchmark_guide.md), then checks the proxy entry point. It writes reports under `artifacts/`. Include unexpected skips in your PR.

For a focused run, use the module that exercises your change.

```sh
python -X utf8 -m unittest tests.test_policy_engine tests.test_upgrade_cli
```

## What to test

- For a policy change, cover one permitted call and one rejected call. Check whether the upstream received each one.
- For an upgrade check, compare the same inputs on both versions. Include a case where the two versions agree but a field the client needs is wrong.
- For stdio or session changes, run the [SDK and Inspector checks](docs/interop.md). For installation or guide changes, [build and test the packages](docs/releasing.md#local-build-rehearsal).

Keep real logs, private policies and model runs out of Git. Add user-visible changes to [Unreleased](CHANGELOG.md#unreleased). The [CI workflow](.github/workflows/ci.yml) pins the quality tools and lists the tested Python and OS versions.
