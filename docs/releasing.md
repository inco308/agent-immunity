<a name="发行与版本管理"></a>

# Releasing Agent Immunity

Complete the [candidate release checklist](release-checklist.md) before finalizing notes or tagging a commit. For installation and policy checks, see the [README](../README.md) and [policy checker guide](doctor.md).

The [release workflow](../.github/workflows/release.yml) publishes an approved main-branch commit. It starts on a `v*` tag push or a manual retry from the same existing tag. Both entry points run the same checks.

<a name="与稳定发行的对应关系"></a>

## Release readiness

| Roadmap item | Current scope |
| --- | --- |
| Protected release process | The workflow checks the tag and version and serializes publication. Before the first upload, a repository administrator configures the `pypi` environment and verifies its effective approvals and tag restrictions. |
| Signing or provenance | GitHub build attestations cover three release files. PyPI has separate PEP 740 attestations for uploaded distributions. GPG and minisign signatures are unavailable. |
| Version support matrix | `requires-python = ">=3.10"` and the CI matrix describe packaging and test coverage. There is no written support period. |
| Migrations and deprecations | The project has [0.2 migration notes](migration_0_2.md), but no formal notice or deprecation period. |
| Security response | The [security policy](../SECURITY.md) identifies the private reporting channel and a best-effort response window. It does not guarantee a response deadline. |

See the [product roadmap](product-roadmap.md) for the stable-release requirements.

<a name="版本的唯一来源"></a>

## Version declarations

Update the `[project]` version in `pyproject.toml` together with the runtime `__version__` in `agent_immunity/__init__.py`.

```text
pyproject.toml                 version = "0.3.0"
agent_immunity/__init__.py     __version__ = "0.3.0"
```

The build imports the package and compares those values with the tag. It also runs the [release notes check](../scripts/check_release_notes.py). The target needs exactly one dated section, a valid calendar date and a nonempty body. English and Chinese draft markers are rejected. The verified UTF-8 body becomes a separate `release-notes` artifact. The GitHub Release job checks its SHA-256 before creating the page. Leave historical version fixtures such as `"gateway": "0.3.0a1"` in `tests/test_codex_pilot.py` unchanged.

The workflow checks the trigger ref, annotated tag object, peeled commit and checkout. A lightweight tag or branch of the same name fails the gate. The commit must be in `origin/main` history. The most recent `ci.yml` run for that full SHA must be a completed, successful `push` on `main`. A missing run, a failed query, an unfinished rerun or any other conclusion stops the build. Check `codex-time-pilot.yml` and `container-deployment.yml` separately for the same main commit, recording results and skips.

Before both PyPI upload and GitHub Release creation, the workflow rechecks the remote annotated tag object's SHA. Recreating a tag can change that object even when the peeled commit stays the same. Protect release tags as well: verification and publication are separate operations.

For a retry, select the same tag as both the workflow ref and the input. Check the [recovery procedure](#failure-and-recovery) first.

```sh
gh workflow run release.yml --ref v0.3.0 -f tag=v0.3.0
```

<a name="首次发行前的一次性配置"></a>

## Before the first release

<a name="1-在-pypi-登记受信任发布者"></a>

### 1. Register a trusted publisher on PyPI

An authorized PyPI maintainer verifies ownership of `agent-immunity` and availability of the intended version. For an existing project, inspect its publisher settings. For an uncreated project, use **Publishing → Add a new pending publisher**. Stop if ownership is unclear or the version is taken.

```text
PyPI Project Name   agent-immunity
Owner               inco308
Repository name     agent-immunity
Workflow name       release.yml
Environment name    pypi
```

A successful first upload turns the pending registration into the project's trusted publisher. All fields must match. For example, PyPI expects the workflow filename `release.yml` and environment `pypi`. A mismatch prevents OIDC authorization in `publish-pypi`.

<a name="2-创建-pypi-环境并加保护"></a>

### 2. Configure the GitHub environment

A repository administrator creates the `pypi` environment under **Settings → Environments** and verifies its protections. Consider requiring at least one reviewer, permitting only `v*` deployment tags and using repository rules to prevent tag replacement or deletion.

<a name="为什么不存-pypi-令牌"></a>

### How upload credentials work

Trusted Publishing binds the upload identity to the owner, repository, workflow filename and environment. The workflow exchanges an OIDC identity for short-lived upload credentials. It stores no long-lived `PYPI_TOKEN`. If the workflow filename or environment changes, update the PyPI registration. A required environment reviewer can verify the commit, build source and digests before allowing publication.

## Sign the business decision

The release workflow checks an approval for the exact tagged commit before building either distribution. An empty [reviewer list](../.github/business-reviewers) disables publication. Enroll a designated reviewer's public signing key on protected `main` through a reviewed change. Keep private keys outside the repository and GitHub Actions. The list uses the [OpenSSH allowed signers format](https://man.openbsd.org/ssh-keygen#ALLOWED_SIGNERS). Replace the placeholder with the public key material.

```text
business-review namespaces="business-v1@agent-immunity" ssh-ed25519 PUBLIC_KEY_BASE64
```

1. Confirm the final release date, version, clean main commit and successful main push. Collect both original model batches for this commit using the [frozen candidate procedure](llm-evaluation.md#review-a-frozen-candidate). Retain the matching evidence directories and all attempts. Investigate unresolved failures and any contrary evidence from the planning control.
2. On that checkout, run the verifier with a fresh output directory and an explicit UTC validity date. Substitute the full SHA and the last authorized date. Append any diagnosed pair replacements in order after their original report.

```sh
python -m scripts.verify_business --candidate FULL_CANDIDATE_SHA --ollama artifacts/llm-eval/candidate/qwen.json --codex artifacts/llm-eval/candidate/codex.json --output-dir artifacts/llm-eval/review-for-signing --approval-until YYYY-MM-DD
```

3. Inspect the verified primary summary, original evidence, model identities, ordering and any shared calculation errors. For each model and case, at least one of its two verdicts must be `pass`. The approval validator independently checks this from the recorded pairs, including when verifying a signed envelope. A blocked command emits no signable record. Do not sign synthetic runs or an unexplained discrepancy. The unsigned decision contains the primary suite, repository, version, SHA, issue and expiry times, both model identities, per-pair verdicts, source and raw report digests, and a digest of the canonical primary review. It omits raw tool results and local paths. Signing authorizes exactly those bytes through the end of the specified UTC day.
4. An enrolled reviewer signs locally with [OpenSSH](https://man.openbsd.org/ssh-keygen). Keep the canonical file unchanged, including the final LF. In a POSIX shell set `REVIEW_KEY` to the authorized signing key path. The packaging command verifies the detached signature against the local reviewer file before writing a new envelope.

```sh
decision=artifacts/llm-eval/review-for-signing/business-decision.json
ssh-keygen -Y sign -f "$REVIEW_KEY" -n business-v1@agent-immunity "$decision"
python -m scripts.business_approval package "$decision" "$decision.sig" artifacts/llm-eval/business-approval.json
```

5. Only after review, store the compact, non-secret envelope in the repository's [Actions configuration variable](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables) using the [GitHub CLI](https://cli.github.com/manual/gh_variable_set). The record stays outside the candidate tree, so recording approval does not change the tested SHA.

```sh
gh variable set AGENT_IMMUNITY_BUSINESS_APPROVAL --repo inco308/agent-immunity < artifacts/llm-eval/business-approval.json
```

The build reads the trust list from the fetched `origin/main` and verifies the signature, namespace, repository, tag version, exact commit, matrix and expiry. Both publication jobs check the supplied envelope against the build digest and check expiry again after any waiting period. The release runner has no private model evidence. A reviewer must verify provenance before signing. Protect the workflow and reviewer list through repository review. A valid signature cannot detect a later unpublished failure for the same SHA. If evidence is superseded or a key is revoked, cancel queued and active release runs, remove the variable and remove revoked keys from main. Reverify the candidate before signing again. Do not rely on a variable update to change an in-flight job.

<a name="每次发行的步骤"></a>

## Publish an approved release

1. Confirm that every intended change is on `main` and its verification is green.
2. Check both version declarations. For a final release use the final version, with no `a1` or `rc1` suffix. An intentional prerelease must have matching package, tag and changelog versions. Ordinary pip resolution generally excludes prereleases by default.
3. Add the unique heading `## [0.3.0] - YYYY-MM-DD` with the actual release date. Move delivered items from `[Unreleased]` into that section and leave future plans under `[Unreleased]`. Remove draft markers such as `Pending release` and `Not yet released`. Run `python -X utf8 scripts/check_release_notes.py 0.3.0` and record the notes digest.
4. Review the finalization PR, wait for `verify`, and merge. For local verification, follow the [build rehearsal](#local-build-rehearsal).
5. Wait for the new **main push** `verify` to succeed and copy its full commit SHA. [Sign the business decision](#sign-the-business-decision) for this same SHA. Make the annotated tag only after approval. Pushing it starts publication. Replace `VERIFIED_COMMIT_SHA` below with that SHA.

   ```sh
   git fetch origin main
   git tag -a v0.3.0 VERIFIED_COMMIT_SHA -m "Agent Immunity 0.3.0"
   git push origin v0.3.0
   ```

6. Follow the three `release` jobs in order: `build`, `publish-pypi` and `github-release`. If the `pypi` environment requires review, approve the upload only after checking the artifact and source.
7. Verify the published version from a clean environment outside the checkout. For example, on POSIX:

   ```sh
   python -m venv /tmp/verify-0.3.0
   /tmp/verify-0.3.0/bin/python -m pip install --no-cache-dir agent-immunity==0.3.0
   /tmp/verify-0.3.0/bin/python -c "import agent_immunity; print(agent_immunity.__version__)"
   /tmp/verify-0.3.0/bin/agent-immunity-check --help
   ```

   On Windows, create the environment in a temporary directory and use the executables under `Scripts`.
8. Verify the version on PyPI, the three GitHub Release attachments (wheel, sdist and `SHA256SUMS`), and their build provenance. In the downloaded artifact directory, run:

   ```sh
   sha256sum --check --strict SHA256SUMS
   gh attestation verify agent_immunity-0.3.0-py3-none-any.whl --repo inco308/agent-immunity
   ```

   On macOS use `shasum -a 256 --check --strict SHA256SUMS`, including in the recovery steps below.
9. After verifying the PyPI files, GitHub Release and provenance, add the `[0.3.0]` Release link to `CHANGELOG.md`, change the `[Unreleased]` comparison base to `compare/v0.3.0...HEAD`, and update installation status on both home pages. For a partial publication, recover first.

<a name="工作流做了什么"></a>

## Workflow stages

| Job | Runner and permissions | Actions |
| --- | --- | --- |
| `build` | Ubuntu, Python 3.12. `contents: read`, `actions: read`, `id-token: write`, `attestations: write` | Check out the annotated tag with full history and no stored checkout credentials. Verify the main push, versions, notes and signed business decision. Build the sdist and wheel. Validate them, attest the release files and save `dist` and `release-notes` artifacts. |
| `publish-pypi` | Ubuntu. `contents: read`, `id-token: write` | Verify the PyPI version is absent. Download `dist` and verify its manifest and package hashes. Stage just the wheel and sdist, recheck approval validity and the remote tag and upload using Trusted Publishing. |
| `github-release` | Ubuntu. `contents: write` | Check out the tag, confirm the commit, download `dist` and `release-notes`, verify their digests, recheck approval validity and the annotated tag and create a Release with three attachments. |

`scripts/check_dist.py` verifies archive names and members, SPDX license metadata and text, matching package versions, Python requirements and dependencies. It independently installs the wheel and sdist, exercises installed commands and writes `dist/SHA256SUMS`. The release build records the SHA-256 of that manifest and of the extracted notes as job outputs. Both publishing jobs check the downloaded manifest against its build digest, then check both packages against that manifest. Only the wheel and sdist belong in the PyPI upload directory. The manifest remains available on GitHub.

Both push and retry runs share `concurrency.group: release` with `cancel-in-progress: false`. Each job has its own permissions, and tag verification and GitHub Release creation receive `GH_TOKEN` at step scope. The release workflow relies on prior CI for the same main commit.

<a name="失败与回滚"></a>

## Failure and recovery

<a name="核对-pypi-上的版本与文件"></a>

### Check what PyPI received

The workflow uploads only when the PyPI version API responds with HTTP `404`. A `200` means the version exists. Any other status, timeout or failed query stops the upload. This workflow does not append files to an existing version.

If approval, service or network failure occurred **before upload**, verify the version is still absent before retrying the same tag. If the source or notes must change, follow the [failed build procedure](#a-tag-exists-but-the-build-failed).

If PyPI already accepted the upload but **GitHub Release creation failed**, download `dist` and `release-notes` from that original run:

1. Run `(cd dist && sha256sum --check --strict SHA256SUMS)`. Match both filenames and SHA-256 digests with `urls[].digests.sha256` in the [PyPI version record](https://pypi.org/pypi/agent-immunity/0.3.0/json). Stop and investigate if one file is missing, the digests disagree or a result is inconclusive.
2. From a clean checkout of the release tag, run `python -X utf8 scripts/check_release_notes.py 0.3.0`. Compare the output with the SHA-256 of the downloaded `release-notes.md`.
3. Immediately before creating the page, run `gh api repos/inco308/agent-immunity/git/ref/tags/v0.3.0 --jq '.object.sha'` and compare it with `tag_object` in the original build's version-check log. Stop if the object changed or the evidence is missing.
4. After those checks, use the original files to complete the GitHub Release.

   ```sh
   gh release create v0.3.0 \
     dist/agent_immunity-0.3.0-py3-none-any.whl \
     dist/agent_immunity-0.3.0.tar.gz \
     dist/SHA256SUMS \
     --title "Agent Immunity v0.3.0" \
     --notes-file release-notes.md \
     --verify-tag
   ```

Rebuilding may produce a different wheel digest because archive timestamps can change. If only the notes file is missing, regenerate it from the same tag with `python -X utf8 scripts/check_release_notes.py 0.3.0 --output release-notes.md`, verify its digest and investigate any mismatch before continuing.

<a name="打了标签但构建失败"></a>

### A tag exists but the build failed

Correct the problem in a new version, such as `0.3.1`. Retain the original public tag as the reference for its original source. The documented exception for removing a mistaken local and remote tag requires confirmation that no publication occurred: the build stopped before publication and the index has no such version. Never move a tag for artifacts already published.

<a name="需要撤回一个已发布版本"></a>

### Yank a published version

Yanking is a separate maintainer decision in the PyPI project settings. Installed environments keep their files. A precise pin such as `agent-immunity==0.3.0` can still install the yanked version with a warning; normal unpinned resolution skips it when selecting an available release. GitHub Release attachments do not change automatically. Publish a corrected version, yank the affected one, then document the reason and replacement in the GitHub Release and changelog. Never replace published files under the same version.

<a name="本地预演"></a>

## Local build rehearsal

Build into an empty directory. The package checks create fresh virtual environments in the system temporary directory, which must be outside the checkout.

```sh
python -m pip install build==1.6.1
python -m build --outdir dist
python -X utf8 scripts/check_dist.py dist
```

The installed-package checks use an independent test upstream. They verify the handshake, environment filtering, the first denied write, a subsequent allowed write on disk and the upstream journal. The script writes and prints the file digests. A local rehearsal does not exercise PyPI identity registration, environment approvals or the OIDC exchange.

<a name="这套流程仍然不提供什么"></a>

## Limits of the release process

- Builds are not guaranteed to be byte-for-byte reproducible across times or environments. A matching digest identifies the downloaded artifact.
- Security conclusions still come from the maintainers' tests and threat model. Independent external review remains open.
- The CI matrix records tested configurations. The project has no published support window or deprecation period. Breaking changes have individual migration notes.
- GitHub build attestations apply to the identified release files. PyPI provenance covers its two uploaded distributions. Rebuilt or repackaged files need their own evidence. The project does not provide GPG or minisign signatures or an SBOM.
- Protect `main`, release tags and the `pypi` environment. Review the commit and digests before approval. The workflow consumes existing main CI results and relies on the integrity of the workflow itself.

<a name="相关文档"></a>

## Related guides

- [Product roadmap and stable-release criteria](product-roadmap.md)
- [Policy checks and diagnostic codes](doctor.md)
- [Upgrade acceptance for downstream users](upgrade-checklist.md)
- [Threat model and private reporting](../SECURITY.md)
