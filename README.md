# Agent Immunity

[简体中文](README_zh.md) · [Client setup](docs/mcp_integration.md) · [Threat model](docs/architecture.md) · [Changelog](CHANGELOG.md)

Agent Immunity checks tool calls between a local MCP client and its server. Allow just `read_file` in one directory, then replay the same calls before a server upgrade to compare permissions and results.

**0.3.0 developer preview** · Python 3.10+ standard library · MCP `2025-06-18` stdio tools subset. The proxy denies unapproved calls by default. Use trusted servers only. A server can still access system resources on its own.

## Read your first file

Already installed? Run `agent-immunity demo` to see two calls forwarded and four denied. [Verify a distribution](docs/doctor.md#install-the-package-or-verify-a-ci-distribution)

The example below uses `examples/` from the source checkout. Run it from the repository root without a model or client.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -I examples/quickstart.py
.\.venv\Scripts\python.exe -I examples/quickstart.py --config
```

**Linux / macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -I examples/quickstart.py
.venv/bin/python -I examples/quickstart.py --config
```

The third command checks that only `read_file` is visible and prints `PASS  read_file(hello.txt) -> Hello from Agent Immunity!`. The last prints JSON. Copy `command` and `args` into a new stdio entry, reconnect and read [hello.txt](examples/readonly/hello.txt). Regenerate the entry if you move the checkout.

## Connect your own tools

1. Save a `tools/list` snapshot from a trusted server. [Grant access](docs/init.md) starting with the [read-only policy](examples/readonly.json). Keep policy and startup files outside writable roots.
2. [Check the catalog](docs/doctor.md), then [generate a client entry](docs/mcp_integration.md) with `agent-immunity config`. Arguments appear in the output, so keep credentials out of them. Remove direct connections that bypass the proxy.

## Check an upgrade

To compare two policies offline, activate your virtual environment and run this from the checkout.

```sh
agent-immunity-check --baseline examples/readonly.json --policy examples/policy.json --json
```

Expect `review` (exit 2). The second policy adds `write_file` and `python_version` and allows reads outside the original directory.

An upstream can change its output without changing its tool list. For example, a [time server upgrade](docs/upgrade-checklist.md) added two weekday fields. To compare live versions, run `python -m pip install ".[interop]"` and use `agent-immunity upgrade`. Each server starts twice and runs the call list once. Use disposable data and keep reports private.

## Interpreting a denial

- Try `agent-immunity explain ARGUMENTS_DENIED`. A pre-dispatch denial stops forwarding. After `RESULT_REJECTED`, a completion-time `AUDIT_UNAVAILABLE` or a disconnect, check for side effects before retrying.
- Sessions forget observed credentials on restart. Use `--protect-env APP_TOKEN` to preload a dedicated variable and remove it from the server environment. See [credential limits](docs/architecture.md) and [audit log access](docs/audit.md).

## What we tested

In fixed tests the proxy blocked 23/24 adverse calls and allowed 7/7 benign calls. It missed A14. W11 delivered an unmarked value. [Cases and limitations](docs/benchmark_guide.md) · [Troubleshooting](docs/troubleshooting.md)

## Contributing

Run `powershell -ExecutionPolicy Bypass -File .\verify.ps1` or `bash verify.sh` from the repository root. Use fictional credentials in tests.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability](SECURITY.md) · [GitHub Action](docs/github-action.md) · [Apache-2.0](LICENSE)
