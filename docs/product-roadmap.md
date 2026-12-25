<a name="从本地-mcp-工具到可部署的-agent-安全产品"></a>

# Roadmap for deploying the local MCP gateway

The current scope is one local client, one trusted stdio server and an explicit policy. The next question is whether an independent maintainer can identify changed permissions and incompatible results during a real upgrade. [Try the upgrade](upgrade-checklist.md) · [Known limits](architecture.md)

<a name="用户与现有选择"></a>

## Intended users and existing options

Start with a team that already runs local tools in CI. Ask them to read a permitted file, find an unexpected grant and explain a changed return value. The [comparison of existing tools](competitive-landscape.md) covers alternate deployment models.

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

The [original findings and verification commands](https://github.com/inco308/agent-immunity/blob/329fa977285616b6b05c55d8ebf5b5d9d7918d9f/docs/product-roadmap.md#developer-preview-audit-of-2026-12-10) describe the tested revision. See [current limits](../SECURITY.md) before deploying.

<a name="如何验证认可度"></a>

## Measuring adoption

The first adoption target is two teams independent of the maintainers completing installation, with at least one still using the project and completing an upgrade in the next version. Record time to first success, protected calls, user-confirmed false denials and reasons for leaving the pilot. Obtain consent before publishing a team's name or case. Downloads, stars and invitations can help identify interviewees.

Developers can report their operating system, host and upstream versions, sanitized policy and expected result in an issue. Follow the private reporting instructions for security findings. The first reference deployment pairs Codex CLI with a third-party time server, with pinned versions, three lifecycle stages and recovery checks. The December plan proposed an independent team trial and redacted call auditing. The gateway now offers an opt-in log with a fixed field list. Team-level operational acceptance and adoption remain open. [Security reporting](../SECURITY.md) · [Pilot instructions](codex-time-pilot.md) · [Audit log](audit.md)

The [launch checklist](launch-playbook.md) covers post-release artifacts and distribution channels. Use the stage criteria above to assess capability and adoption.
