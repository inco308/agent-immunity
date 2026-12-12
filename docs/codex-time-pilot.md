<a name="在-codex-中安装升级和回退时区工具"></a>

# Install, upgrade and roll back a time tool in Codex

This pilot connects the Codex CLI MCP host to an installed Agent Immunity wheel and the independently maintained `mcp-server-time` package. Before rolling out an upstream upgrade, use it to check which tools the host discovers, whether business results match the selected version and whether rollback restores the original configuration. [Upstream source](https://github.com/modelcontextprotocol/servers/tree/850b1542e2a800369f627232f256f1e4ecb15e54/src/time) · [Codex App Server documentation](https://developers.openai.com/codex/app-server/)

<a name="这次试用的配置"></a>

## Tested configuration

| Component | Selection |
| --- | --- |
| Coding host | Codex CLI 0.167.0-alpha.3.2, App Server stdio interface |
| Gateway | 0.3.0 wheel built from the checkout under test |
| Initial and rollback upstream | mcp-server-time 2025.8.4. [Distribution](https://pypi.org/project/mcp-server-time/2025.8.4/) |
| Upgraded upstream | mcp-server-time 2025.9.25. [Distribution](https://pypi.org/project/mcp-server-time/2025.9.25/) |
| Protocol and environment | MCP 2025-06-18, Python 3.12, upstream Python SDK 1.30.0 |

Both versions convert 09:00 UTC to 18:00 in Tokyo with an offset of +9.0h. The newer release adds `day_of_week` to the source and destination times. Checking the package identity and the shape of the result helps distinguish these historical versions.

The local policy registers only `convert_time` and permits one conversion per session. The direct upstream also offers `get_current_time`. The proxied host sees the conversion tool alone. A second valid conversion in the same session should receive `TRANSITION_DENIED`. The pilot checks the tool result and the reserved decision metadata separately. [Pilot policy](../pilot/codex_time/policy.json)

<a name="从干净环境复现"></a>

## Reproduce the pilot in a clean environment

Run from the repository root with Python 3.12 and Node 24. Use a dedicated test account or a GitHub-hosted runner for the host exercise. On a personal account, `--preflight-only` checks the installed third-party catalogs and policy without connecting the automated host to existing MCP registrations.

```bash
python -m pip wheel --no-deps --wheel-dir artifacts/pilot-wheels .
python -X utf8 pilot/codex_time/prepare.py --root artifacts/pilot-env --wheel artifacts/pilot-wheels/agent_immunity-0.3.0-py3-none-any.whl
npm ci --prefix pilot/codex_time --ignore-scripts --no-audit --no-fund
python -X utf8 -m pilot.codex_time.run --codex pilot/codex_time/node_modules/.bin/codex --environment artifacts/pilot-env/environment.json --output-dir artifacts/time-pilot-run
```

On Windows, `--codex` can point to the matching `codex.exe`. Choose a fresh output directory for each run. Configuration and data stay in that run's project. The preparer creates separate environments for the gateway and the two upstream versions. It checks upstream wheel hashes, dependency consistency and Python import locations. A failed preparation leaves the previous environment description usable.

The runner captures both upstream catalogs, then checks each with the installed policy checker. After both pass, it verifies that the test account has no MCP registrations and creates `host-project/.codex/config.toml` in the run's Git project. The file consists of one `mcp_servers.time_pilot` assignment containing the gateway command and arguments for that stage.

For each stage, the runner passes the file's contents as one `-c` argument to `codex mcp get time_pilot --json` and checks the host's parsed command and arguments. It passes the identical assignment to a new Codex App Server and uses a temporary thread to discover and call the tool. The assignment applies to those two processes. The upgrade atomically switches the upstream interpreter in the project. Rollback restores the original file bytes. All three stages check both the conversion and the session-level refusal.

`report.json` records versions, tool names, the UTC/Tokyo conversion, presence of weekday fields, refusal codes, configuration digests and durations. Initial and rollback digests should match and differ from the upgrade digest. On failure, the runner records `failed` and the failure type, restores the most recent accepted project configuration and exits nonzero. If the first stage fails, it removes the unaccepted configuration. A failed restore records `rollback_error_type`. Reconnect after restoring files and repeat the business check.

<a name="在平时使用的编码宿主中接入"></a>

## Connect the tool to your usual coding host

Check that the absolute paths from the pilot refer to the intended local installations. If the trusted project has no `time_pilot` entry, place the generated `mcp_servers.time_pilot` assignment at the start of the project's `.codex/config.toml`, before the first TOML table header. If the entry already exists, save the old configuration before updating its `command` and `args`. Open the workspace, verify that the host lists `time_pilot.convert_time`, then run the conversion above. Reconnect after an upgrade. To roll back, restore the previous configuration and its verified virtual environment. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

The automated check exercises discovery, the real tool connection and a policy refusal through the host's thread-level MCP interface. Its evidence covers neither model planning nor every IDE interface. Independent installation and upgrade by an external user remain to be tested.
