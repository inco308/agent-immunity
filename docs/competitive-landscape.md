<a name="mcp-工具代理与升级验收的源码对照"></a>

# Source comparison of MCP proxies and upgrade checks

Review date: 2026-12-10. Agent Immunity baseline: `18c36fa`. The observations below describe the linked commits. The review examined source and tests only. It did not install the external projects or measure them on a common workload. The research and industry references come from an earlier survey.

Runtime interception, session labels, contract comparison, policy replay and observation of file changes all have public implementations. The practical question is whether a team can use one upgrade report to locate a mismatch with its existing policy, review the candidate grants, identify affected clients and connect observations to a deployment decision. This sample does not establish priority or novelty.

<a name="源码与测试"></a>

## Source and test evidence

| Project | Behavior at the reviewed revision | Implication for Agent Immunity |
| --- | --- | --- |
| Bawbel Gate | The proxy forwards after an execution decision and labels returned data with its source. Tests cover hidden, denied and forwarded calls. A tool-digest change can pause the service. [Proxy](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/src/bawbel_gate/mux/proxy.py#L316-L383) · [Integration tests](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/tests/test_mux_proxy.py#L50-L109) · [Drift handling](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/src/bawbel_gate/mux/proxy.py#L216-L236) | A proxy can combine enforcement, session labels and change detection. Source labels have a different granularity from bounded credential-value matching. |
| mcpwall | Its message handler returns immediately on denial and writes to the child process only on allowance. The integration tests cover both in one session. [Handler](https://github.com/behrensd/mcpwall/blob/0a17287ead9cb53d4b6fd8331be001a23835aba0/src/proxy.ts#L247-L269) · [Tests](https://github.com/behrensd/mcpwall/blob/0a17287ead9cb53d4b6fd8331be001a23835aba0/src/__tests__/integration.test.ts#L287-L383) | Pre-dispatch interception is established practice. The narrow guarantee in this branch is that the denied request was never forwarded. |
| SecAI-Hub mcp-firewall | The tests check decisions. The integrator implements enforcement. [Policy decisions](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/policy.go#L451-L543) · [Label recovery](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/recovery.go#L55-L106) · [Flow tests](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/main_test.go#L891-L935) | Its reconnect recovery is relevant. Agent Immunity remembers observed values within a session. A trusted host can preload known values again on restart. |
| Pipelock | A candidate configuration can recompute decisions for historical inputs. Some conditions retain evidence only. Replay does not execute the tools. [Configuration replay](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/cli/policy/replay.go#L94-L134) · [Tool decisions](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/capture/replay.go#L396-L425) · [Regression tests](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/cli/policy/replay_integration_test.go#L122-L190) | Agent Immunity's candidate drill compares declarations and supplied observations. It does not recalculate decisions for historical inputs automatically. |
| mcpdiff | It reports the details of a narrowed input enum. [Enum comparison](https://github.com/samlader/mcpdiff/blob/564a17af45d6a8739b9e002ae11f819a2cefda40/src/diff/schema.ts#L109-L186) · [Regression tests](https://github.com/samlader/mcpdiff/blob/564a17af45d6a8739b9e002ae11f819a2cefda40/test/diff.test.ts#L10-L24) | The reviewed report is more granular than Agent Immunity's enum drift summary. |
| MCP Contracts | Schema comparison covers array members, nested declarations and required fields. [Subschema comparison](https://github.com/mcp-contracts/mcp-contracts/blob/956855293f460b1bc7d4484fe9ede5854ee9d449/packages/core/src/diff-schema.ts#L569-L670) · [Required-field tests](https://github.com/mcp-contracts/mcp-contracts/blob/956855293f460b1bc7d4484fe9ede5854ee9d449/packages/core/src/diff-schema.test.ts#L33-L75) | Evaluate whether existing reports meet the need before expanding local schema analysis. |
| mcp-eval-gate | It records A and exercises executable cases against B. Skips affect the consistency assessment. Tests separate output changes from contract changes. [A/B comparison](https://github.com/Umer-2612/mcp-eval-gate/blob/6597c127eda0fd4d045c99475df20bad90318faf/src/mcp_eval_gate/compare.py#L19-L45) · [Tests](https://github.com/Umer-2612/mcp-eval-gate/blob/6597c127eda0fd4d045c99475df20bad90318faf/tests/test_cli.py#L253-L283) | There is precedent for live cross-version comparisons. An offline Agent Immunity drill needs the caller to collect the observations first. |
| mcp-assert | The checker evaluates several assertions in order. Its watch facility reruns tests when a case file changes. [Assertions](https://github.com/blackwell-systems/mcp-assert/blob/22318cac1230b6b9e5152d81d980cfb87223af58/internal/assertion/checker.go#L57-L87) · [Watch implementation](https://github.com/blackwell-systems/mcp-assert/blob/22318cac1230b6b9e5152d81d980cfb87223af58/internal/runner/watch.go#L1-L15) | The assertion handling is relevant. Its file watch establishes when to rerun a test, not which files a tool wrote. |
| mcp-behaviour-guard | It groups observations by tool, checks observer availability and compares file sizes and content digests. [Execution and coverage](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/src/mcp_behaviour_guard/engine.py#L489-L561) · [Filesystem observer](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/src/mcp_behaviour_guard/observers/filesystem.py#L29-L83) · [File tests](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/tests/test_filesystem_observer.py#L9-L21) | This directly overlaps with side-effect acceptance. |

<a name="本地复核与优先级"></a>

## Local verification and priorities

Two detection gaps were confirmed at `f9de5ed`. The regression tests define the scope of the fixes.

1. **File content.** Metadata-only snapshots can miss a same-size edit with unchanged recorded timestamps. `--watch-content` can report a changed digest and fail a forbidden-path assertion. The tests also cover incomplete scans and read errors. A file restored between two snapshots can still leave no observed difference. [Content-mode tests](../tests/test_watch_cli.py) · [Snapshot tests](../tests/test_watch_snapshot.py)
2. **Enum drift.** Narrowing an input enum from two options to one used to leave the change list empty even though both checks reported `SCHEMA_REVIEW`. The drill now reports the top-level parameter, direction and option counts while omitting the values. [Regression tests](../tests/test_enum_drift.py)
3. **Value to a maintainer.** Use the `locale` example and an independently maintained upstream to compare an existing toolchain with this workflow. Record investigation time, incorrect decisions, missing evidence and rollback outcome. Verify the tested policy, catalog, build and run time. A digest can bind observations to the effective policy and visible catalog, yet an old observation can still match identical inputs. The upstream's self-reported version is a separate piece of evidence. [Upgrade checklist](upgrade-checklist.md)

<a name="学术来源"></a>

## Research background

| Work | Contribution described in the survey | Relationship to Agent Immunity |
| --- | --- | --- |
| [Progent](http://export.arxiv.org/abs/2504.11703) | Programmable least-privilege policies for tool calls, with dynamic restriction. | The local `Policy` offers a simpler engineering implementation of permission checks. |
| [CaMeL](https://arxiv.org/html/2503.18813v2) | Capability and data-flow isolation to protect control flow. | Agent Immunity matches bounded textual representations. It does not bind a security label to each value. |
| [IsolateGPT](https://www.ndss-symposium.org/wp-content/uploads/6A-f1131-Wu.pdf) | Hub-and-spoke execution isolation and least-privilege domains. | OS-level isolation is outside this gateway's scope. |
| [AgentDojo](https://scholar.google.fr/citations?view_op=view_citation&hl=zh-CN&user=L-XVbBAAAAAJ&citation_for_view=L-XVbBAAAAAJ:IWHjjKOFINEC) | Dynamic evaluation of agents interacting with untrusted inputs. | The early local comparison used eight fixed scenarios on a substantially smaller scale. |

Describe the project's engineering trade-offs and evidence. The underlying ideas of permission checks and credential tracking predate this project.

<a name="已被验证的行业教训"></a>

## Industry evidence

An IBM security advisory documents a filtering failure involving nested input structures in ContextForge. It illustrates why argument shape, extra fields and nesting limits matter. Agent Immunity has its own documented limitations, including the unrecognized secret in A14. Validation of types and structure alone cannot establish complete protection. [IBM advisory](https://www.ibm.com/support/pages/node/7285720)

<a name="定位建议"></a>

## Intended use

The intended user maintains local MCP tools and needs to verify an upstream upgrade. Examine the original policy with the old and new snapshots, then the candidate policy with the new snapshot. Distinguish client-visible input changes from observed tool behavior. Only a pre-dispatch policy denial establishes that the gateway withheld the request. Filesystem snapshots cover the watched paths at the observation points. Network effects need independent receiver evidence.

<a name="未核实与复核方法"></a>

## Limits of the comparison

Docker MCP Gateway and IBM ContextForge were assessed from their own documentation. The survey of Progent, CaMeL and IsolateGPT did not verify experimental settings or applicability. The Snyk Agent Scan review covered its README and did not measure detection. The mcp-firewall observations above come from source review without a black-box run.

For a future decision-level comparison, map the 24 fixed policy cases from `agent_immunity/dataset/cases.json` to each decision interface with a separate adapter. Record per-case differences in a separate report and keep the project's own benchmark scores tied to their original implementation.
