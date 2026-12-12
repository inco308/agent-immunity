<a name="从本地-mcp-工具到可部署的-agent-安全产品"></a>

# Roadmap for deploying the local MCP gateway

This roadmap dates from 2026-12-09. The verified user path connects one client over stdio to one trusted upstream. Cross-platform tests and an independent SDK exercise tool allowlists, selected argument constraints and bounded credential matching. The real-model studies used small samples and fixed model configurations. Their per-run records and limitations are documented separately. Adoption, long-term reliability and independent security review still require evidence. [Evaluation methods](llm-evaluation.md) · [Snapshots](../results/llm/) · [Threat model](../SECURITY.md)

<a name="用户与现有选择"></a>

## Intended users and existing options

An initial pilot could involve a team that maintains two or three local MCP tools and tests changes in CI. The task is to discover policy mismatches after an upstream upgrade and verify whether a denied request produced a file or network effect before handing the upgrade to colleagues. Demand for this workflow remains a hypothesis.

| Need | Existing option in the survey | Project decision |
| --- | --- | --- |
| Manage local processes and credentials | Docker MCP Gateway provides containerized execution, per-service credentials and call tracing. [Documentation](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/) | Combine with an existing isolation layer first. Verify the actual deployment with side-effect checks. |
| Manage services across teams | IBM ContextForge provides registration, aggregation, centralized management and plugins. [Project](https://github.com/IBM/mcp-context-forge) · [Plugins](https://ibm.github.io/mcp-context-forge/using/plugins/plugins/) | Measure the cost of reusing a policy across tools before designing a central control service. |
| Confirm actions in an editor | VS Code provides tool approval settings. [Documentation](https://code.visualstudio.com/docs/agents/run/approvals) | Compare setup time, false denials and policy reuse with built-in approval and with validation inside the tool. |
| Apply default-deny, versioned policy | SecAI-Hub mcp-firewall makes decisions for servers, tools and arguments, with session taint, chained auditing and Ed25519 receipts. The integrator is responsible for enforcement. [Source comparison](competitive-landscape.md) | Other gateways already combine decisions and forwarding. Test whether upgrade comparisons and observations reduce maintenance work. Document limits on persistent auditing, roles and credential tracking across connections. |
| Restrict individual tool calls | Progent describes programmable least-privilege control and dynamic restriction. [Paper](http://export.arxiv.org/abs/2504.11703) | Treat this as a precedent for the policy model. |
| Inspect components before deployment | Snyk Agent Scan, formerly mcp-scan, scans agents, MCP servers and skills for injection and vulnerabilities. [Project](https://github.com/snyk/agent-scan) | Component scanning complements checking whether an upstream upgrade still fits an existing policy. |

The [source comparison](competitive-landscape.md) distinguishes static review, test evidence and claims that still need verification.

<a name="交付与验收"></a>

## Delivery and acceptance

The following are proposed milestones. Claims marked for validation require test records or feedback that pilot participants have agreed to share.

| Stage | Deliverable | Exit criterion |
| --- | --- | --- |
| Developer preview | Offline policy checks, independent catalog capture, wheel and sdist with checksums | Install the artifacts in a clean environment and run the proxy, checker and benchmark. Missing tools, type drift and unsupported constraints produce reproducible diagnostics. CI covers this stage. [Checker guide](doctor.md) |
| Real-client pilot | A versioned integration for a commonly used coding host, an external upstream, and upgrade and rollback instructions | Run an authorized call and an expected refusal before and after upgrade from a clean environment. Record versions, setup time and actual file or network outcomes. The existing Inspector integration provides a starting point. |
| Team deployment | Redacted auditing by default, diagnostics, bounded shutdown and backpressure handling, and a least-privilege deployment reference | Demonstrate bounded behavior for a slow client, crashed upstream and unavailable audit storage. Inspect audit samples for credentials and rehearse rollback and incident investigation. |
| Broader enforcement | Separate policy decisions from execution adapters and add a host or container boundary before assessing remote MCP, identities and tenant policy | Verify identity, policy version and execution path at every entry point. Independently assess direct resource access outside the gateway. Cross-session tracking needs explicit lifecycle, revocation and tenant isolation. Keep raw credentials out of shared persistent storage. |
| Stable release | Support matrix, migration and deprecation policy, protected publishing, signatures or provenance, and a security contact | An independent party installs the public version, checks provenance, upgrades and rolls back. Obtain at least one external security review and publish known issues and fix status. |

The [Linux Docker example](container-deployment.md) exercises the least-privilege deployment reference using container file-access checks and artifacts observed on the host. The remaining team-deployment criteria need their own evidence.

<a name="2026-12-10-开发预览审计"></a>

## Developer preview audit of 2026-12-10

The audit used `a65d29a`. The best-supported use was policy checking and upgrade acceptance for a trusted local MCP server. Start with a known policy and catalog, review candidate grants when the catalog changes, then verify real results and file changes with fixed calls. The audit introduced no new command or runtime dependency.

| Priority | Finding and resolution | Verification |
| --- | --- | --- |
| High | A missing watch record could appear to show no change, and duplicate call IDs could overwrite observations. The drill now indexes and checks the same observation and rejects missing evidence and duplicate IDs. | [Evidence regressions](../tests/test_drill_evidence.py) |
| High | Combined assertions could stop after the first clause and conflate booleans with numbers. The drill checks each clause and preserves the failure reason in text reports. | [Business and side-effect checks](upgrade-checklist.md) |
| High | Earlier contribution guidance treated every denial as proof of no side effects. The guides distinguish refusals before forwarding, rejected results and unknown outcomes. | [Security](../SECURITY.md) · [Troubleshooting](troubleshooting.md) |
| Medium | The packages omit repository examples and interactive initialization cannot replace an existing draft. The READMEs identify the two starting points and require a new output file. | [English README](../README.md) · [Chinese README](../README_zh.md) |
| Medium | The two publishing jobs rechecked the remote tag at different points. They now share a check, and the recovery path also verifies both distribution files. | [Release guide](releasing.md) · [Regression tests](../tests/test_release.py) |

Keep the standalone commands for offline preflight, observing calls and evaluating an upgrade. They serve different stages of the review. Fix reproducible inconsistencies, such as reading the same file twice or applying different rules in different entry points. If the drill grows, separate observation parsing and assertion evaluation from console rendering. Reuse the same samples to verify JSON, exit codes and failure reasons.

For each release, check cross-platform CI, containers and third-party trials against the actual candidate. An independent maintainer should be able to install the package and upgrade and roll back an external upstream. Record elapsed time, incorrect decisions and steps that need explanation. The A14 miss and W11's default allowance remain part of the evidence. File snapshots cannot establish whether a temporary write occurred between observations. [Candidate checklist](release-checklist.md) · [Benchmark guide](benchmark_guide.md)

<a name="如何验证认可度"></a>

## Measuring adoption

The first adoption target is two teams independent of the maintainers completing installation, with at least one still using the project and completing an upgrade in the next version. Record time to first success, protected calls, user-confirmed false denials and reasons for leaving the pilot. Obtain consent before publishing a team's name or case. Downloads, stars and invitations can help identify interviewees.

Developers can report their operating system, host and upstream versions, sanitized policy and expected result in an issue. Follow the private reporting instructions for security findings. The first reference deployment pairs Codex CLI with a third-party time server, with pinned versions, three lifecycle stages and recovery checks. The December plan proposed an independent team trial and redacted call auditing. The gateway now offers an opt-in log with a fixed field list. Team-level operational acceptance and adoption remain open. [Security reporting](../SECURITY.md) · [Pilot instructions](codex-time-pilot.md) · [Audit log](audit.md)

The [launch checklist](launch-playbook.md) covers post-release artifacts and distribution channels. Use the stage criteria above to assess capability and adoption.
