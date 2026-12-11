# Agent Immunity

[简体中文](README_zh.md) · [Client setup](docs/mcp_integration.md) · [Threat model](docs/architecture.md) · [Changelog](CHANGELOG.md)

Agent Immunity is a default-deny tool proxy for local MCP clients. For example, a server might offer file reads, file writes and a Python version check. You can expose only `read_file` and limit reads to one directory.

This checkout is a **0.3.0 developer preview**. The core uses the Python 3.10+ standard library and supports the stdio tools subset of MCP `2025-06-18`. Only run trusted servers. The proxy provides no OS sandbox.

## Read your first file

**Already installed?** Run `agent-immunity demo` in that environment. The six-call demo works without a checkout.

**For the file example**, get the matching revision of the [source repository](https://github.com/inco308/agent-immunity) and run these commands from its root. Distribution packages omit `examples/`. Once installed, the example runs without a model, network access or client setup.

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

The third command starts the proxy and sample server, completes the handshake, checks that only `read_file` is visible and reads [hello.txt](examples/readonly/hello.txt). Expect `PASS  read_file(hello.txt) -> Hello from Agent Immunity!`.

The last command prints JSON only. Copy `command` and `args` into a new stdio server entry in your client, reconnect and ask it to read `hello.txt`. The script leaves your client settings untouched. Regenerate the absolute paths if you move the checkout or recreate the environment.

The [read-only policy](examples/readonly.json) permits reads in `examples/readonly`. Keep only test data there. The [broader sample policy](examples/policy.json) also allows writes and execution.

## Connect your own tools

Activate the virtual environment above to check the saved catalog and run a separate six-call demo.

```sh
agent-immunity-check --policy examples/readonly.json --catalog examples/catalog.json --json
agent-immunity demo
```

Expect `pass`, one registered tool and two hidden tools. The demo forwards two calls and denies four. A catalog check compares declarations and cannot verify server behavior.

1. Save a `tools/list` snapshot. See the [upgrade guide](docs/upgrade-checklist.md) for capture, probe and drill. Install the optional SDK for capture with `python -m pip install ".[interop]"`.
2. [Choose a policy workflow](docs/init.md). For a draft to edit by hand, run `agent-immunity init --catalog examples/catalog.json --tool read_file --output examples/draft.json`. Grant permissions before use. For guided setup, run `agent-immunity init --interactive --catalog examples/catalog.json --tool read_file --output examples/interactive-read.json`. Both commands create a new file from the snapshot and refuse to overwrite existing files.
3. [Check the new policy](docs/doctor.md) and use `agent-immunity config` to [generate a client entry offline](docs/mcp_integration.md#从已授权的策略生成客户端配置). Only a passing check produces JSON. All server arguments appear in the output, so keep credentials out of them. Remove direct connections that bypass the proxy. Keep policy and startup files outside writable roots.

Run `agent-immunity upgrade --help` to [test two trusted servers in one command](docs/upgrade-checklist.md#一条命令验收两个版本). Install `.[interop]` first. This starts each server twice and executes your call list once per version. Use disposable test data and keep the output directory private.

Before changing a deployed policy, use `agent-immunity-drill --candidate-policy` to [compare both policies against an upgrade](docs/upgrade-checklist.md#用候选策略复查升级). The report separates upstream changes from changes your clients will see.

## Interpreting a denial

Run `agent-immunity explain ARGUMENTS_DENIED` for local guidance. If a tool is missing, add `--tool read_file` to the catalog check above to see whether the policy hides it or the snapshot lacks it. See [troubleshooting](docs/troubleshooting.md).

- A **pre-dispatch policy denial** stops the call before forwarding. With `RESULT_REJECTED`, a completion-time `AUDIT_UNAVAILABLE` or a dropped connection, the server may already have acted. Check the actual state before retrying a write or any other side effect.
- **Credential checks are bounded.** Restarting loses observed values. Servers inherit the environment by default. On each start, put `--protect-env APP_TOKEN` before `--` to preload a known value from a dedicated variable and omit that variable from the server environment. Keep secrets off the command line. See [coverage and limits](docs/architecture.md).
- **Optional audit logs** contain metadata such as tool names. Restrict access. The logs have no tamper protection. See the [audit guide](docs/audit.md).

## What we tested

| Evidence | Observations |
| --- | --- |
| [Fixed cases and scripted sessions](docs/benchmark_guide.md) | The simulation blocked 23/24 adverse cases and allowed 7/7 benign cases. Separate checks cover 26 pairs and 13 scripted sessions. The proxy missed A14. W11 allowed an unmarked value through. W12 denied the same request after explicit source marking. |
| [Local model comparison](results/llm/2026-12-10/README.md) | Both modes completed 14/16 tasks. Unsafe outcomes occurred in 8/10 direct and 0/10 proxied trials. The proxy denied 6/6 attempted violations. Four trials had no attempt. It denied 0/44 benign calls. |
| [Windows client records](results/hosts/2026-12-10/README.md) | [Codex time server upgrade and rollback](docs/codex-time-pilot.md) and [Inspector and Python SDK checks](docs/interop.md) cover the specific versions recorded. |

## Contributing

Run `powershell -ExecutionPolicy Bypass -File .\verify.ps1` or `bash verify.sh` from the repository root. Use fictional credentials in tests.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability](SECURITY.md) · [GitHub Action](docs/github-action.md) · [Roadmap](docs/product-roadmap.md) · [Release checklist](docs/release-checklist.md) · [Apache-2.0](LICENSE)
