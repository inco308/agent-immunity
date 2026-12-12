<a name="立项与分发清单维护者用"></a>

# Maintainer launch and distribution checklist

This plan, dated 2026-12-03, sets out the sequence for testing whether developers will try the project and keep using it. For supported capabilities and stage acceptance criteria, see the [product roadmap](product-roadmap.md). For packaging and publication, see the [release procedure](releasing.md).

<a name="判断依据"></a>

## Rationale

Developers already have tools for scanning (Snyk Agent Scan), execution (ToolHive and Docker MCP Gateway), runtime security (nono and HOL Guard) and gateway management (ContextForge). Open-source implementations also cover in-proxy enforcement, contract drift and side-effect observation. The question for this project is whether combining policy comparison and observed behavior in one upgrade report saves a maintainer time. [Source comparison](competitive-landscape.md)

The first-use target is two minutes to see a concrete result and understand what extra evidence the project provides.

<a name="阶段一安装与分发验收"></a>

## Stage 1. Installation and distribution checks

| Activity | Status in the plan | Completion criterion |
| --- | --- | --- |
| Install the target version from PyPI | Check per version | Verify ownership and version, install in a clean virtual environment and run `agent-immunity demo`. For a local candidate, run `python -m pip install .` from the matching checkout. |
| Dependency-free demo | Complete | Four of six calls are denied before forwarding. The upstream receives the two allowed calls and the demo exits `0`. |
| English and Chinese READMEs | Complete | English is the default landing page. Both editions explain the limitations. |
| PyPI Trusted Publishing, GitHub Release and provenance | Check per version | Compare the target version's files, digests and attestations on PyPI and GitHub following the [release procedure](releasing.md). |
| Contribution guide, issue forms and PR template | Complete | A new contributor can find the path for adding a case. |
| GitHub Action for upgrade checks | Check per reference | Pin `uses:` to a verified full commit or an existing version tag. Exercise `pass`, `review` and `error` and update the reference explicitly during upgrades. |
| Repository topics | Complete at the time of the plan | Nine topics, including `mcp`, `llm-security` and `prompt-injection`. |

<a name="阶段二一次性人工动作只能由维护者做"></a>

## Stage 2. Maintainer setup

1. Register the PyPI Trusted Publisher for owner `inco308`, repository `agent-immunity`, workflow `release.yml` and environment `pypi`. Use the trusted publisher without an API token.
2. Create the GitHub `pypi` environment and consider a required reviewer for explicit release approval.
3. For the social preview, capture the demo output showing four refusals before forwarding and two successful upstream calls.
4. Use the About description to say what the project does and how the user can verify a refusal. Avoid unqualified security and enterprise-readiness claims.
5. Take a release's final notes from the corresponding `CHANGELOG.md` section and attach the wheel, sdist and `SHA256SUMS`.
6. The original plan counted 29 open PRs. Its proposed cleanup was to consolidate related work into two or three reviews, or close stale proposals and index the relevant material under `docs/internal/`. Check the current queue before using that estimate.

<a name="阶段三可被引用的产物按此顺序每次一个"></a>

## Stage 3. Evidence to share

1. Record a 30-second terminal session with asciinema or a GIF, from `pip install` through `agent-immunity demo` to the `PASS` line. Use it on the README where it can replace a written walkthrough of the same output.
2. The [time-server upgrade and rollback](interop.md#compare-upgrades-and-rollbacks-with-the-same-catalog) already demonstrates drift with identical catalogs. An assertion on a new field identifies an observation from the wrong version. Time saved by an independent maintainer remains unmeasured.
3. Create a comparison table for three to five public implementations using the fixed decision fixtures in `agent_immunity/dataset/cases.json` and their existing oracle. Record differences separately for each implementation. Keep those results separate from the project's own score.
4. Add a reader's guide to the small real-model snapshots under `results/llm/`. Report what happened on those inputs and which cases the gateway missed.

<a name="阶段四分发动作产物就绪后"></a>

## Stage 4. Distribution after the evidence is ready

| Channel | Material | Maintainer action |
| --- | --- | --- |
| Show HN | A title naming one result | Explain coverage and limitations in the opening comment. |
| r/netsec, r/LocalLLaMA, r/mcp | The same evidence where relevant | Follow each community's posting rules and avoid duplicate promotion. |
| MCP community Discord | A reproducible demonstration | Include the context and result with the repository link. |
| Curated lists | `punkpeye/awesome-mcp-servers`, `wong2/awesome-mcp-servers` and `ismailkho/awesome-mcp-servers-security` | Check each list's inclusion requirements before opening a PR. |
| GitHub Action | An upgrade check for a project that currently checks changes by hand | Raise it only where it addresses an existing issue. |

Possible Show HN titles:

- `Show HN: An MCP proxy demo that checks which calls reached the server`
- `Show HN: Offline policy drift check for MCP servers, before you upgrade`
- `Show HN: A local MCP policy proxy with a six-call demo`

<a name="阶段五可观察的判据"></a>

## Stage 5. Adoption signals

| Signal | Window | Interpretation in the plan |
| --- | --- | --- |
| Weekly PyPI downloads | Four weeks after release | Below 100 per week was proposed as a reason to revisit the first-use experience. |
| Independently submitted issues or PRs | Ongoing | Look for reports from people who actually ran the project. |
| External contributions to `cases.json` | Ongoing | Check whether the smallest contribution path works. |
| Two external teams install from the guides | Eight weeks | First adoption milestone in the roadmap. |
| One of the two teams stays through an upgrade | Twelve weeks | Evidence of continued use. |

<a name="不要做"></a>

## Limits on launch work

Prioritize actual user trials before adding more verification branches. Assess demand before rebuilding the project around audit chains, Ed25519 receipts or identity roles. Keep production, enterprise and comprehensive-protection claims out of the README and social posts. Publish the sample size and the number of runs in which the model attempted a violation, including a zero denominator when applicable.
