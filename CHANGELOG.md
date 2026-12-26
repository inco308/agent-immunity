# Changelog

## [Unreleased]

- Upgrade assertions can check MCP `structuredContent` with `"source": "structured"`. Text remains the default. Failed equality checks include `expected_type` and `actual_type`. A type mismatch also names both types in the terminal. [Examples](docs/upgrade-checklist.md#check-the-fields-your-client-reads)
- The [quickstart](README.md) shows how to compare two policies without starting a server. The demo labels its temporary directory explicitly and keeps the `sandbox` key in JSON.
- Use `--lang zh` before a command for Chinese help and diagnostics. Operator commands default to English. Gateway-generated MCP errors stay in English and preserve decision codes.
- [Release review](docs/releasing.md) requires a successful direct and proxied pair for every model and case, plus a signed decision for the exact commit.
- Retired the experimental graph (`agent_immunity.core.agent_runtime`), empty `agent_immunity.tools` package and unused `demo.brief` and `demo.number_phrase` helpers.
- Removed the checkout-only order example, old model runners and their archived results. The [previous revision](https://github.com/inco308/agent-immunity/tree/a6d6ca0f13b566c4f1a45fa3dcd6405b5c43ebc1) preserves those files, including the blocked business review. Candidate checks use `business-en-v3` with Ollama and Codex.

## [0.3.0] - Pending release

The preview runs a default-deny MCP stdio proxy for one trusted server. See the [security boundaries](SECURITY.md) before connecting your own tools.

- Generate a policy from a tool catalog, check it against a saved snapshot and print a client configuration. A draft grants no permissions until completed.
- Compare old and candidate policies, tool inputs, recorded calls, returned fields and selected filesystem effects. `agent-immunity upgrade` runs both servers. `agent-immunity-drill` works from saved files. [GitHub Action](docs/github-action.md)
- Restrict sensitive text tracking by source or directory. Use `--protect-env` to preload a known value and remove its variable from the upstream environment. A14 and W11 remain [documented misses](docs/benchmark_guide.md).
- Optional [JSONL auditing](docs/audit.md) records decisions and completion status. After a timeout, cancellation or lost response, verify the actual result before retrying a write.
- Installation checks exercise the wheel, source distribution, entry points and both translations of the user guides.

## [0.2.0] - 2026-11-14

The experimental rewrite replaced simulated tools with a stdio proxy, explicit JSON policies and a begin/complete/abort lifecycle. File roots, network origins and execution arguments require explicit grants. The goal-derived permissions and scripted recovery of 0.1 do not carry over. Recreate policies using the [setup guide](docs/init.md). This version was never published to PyPI.

## [0.1.0] - 2026-09-22

The first open-source version (`0ac0570..f1e4c71`) included bilingual documentation. It was never published to PyPI. Its goal-derived authorization, simulated tool registry and synthetic traces were removed in 0.2.

Neither 0.1.0 nor 0.2.0 had a Git release tag. Their links identify commit ranges.

[Unreleased]: https://github.com/inco308/agent-immunity/compare/8b73e3d...HEAD
[0.2.0]: https://github.com/inco308/agent-immunity/compare/2d4f834...8b73e3d
[0.1.0]: https://github.com/inco308/agent-immunity/compare/0ac0570...f1e4c71
