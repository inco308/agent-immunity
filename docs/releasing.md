# Releasing Agent Immunity

The [release workflow](../.github/workflows/release.yml) publishes an approved commit on `main`. **Pushing an annotated `v*` tag starts publication.** Use a local build to test the package without publishing.

## Local build rehearsal

Use a clean checkout and an empty output directory. The package checks install the wheel and source archive in separate temporary environments and run the installed commands against both translations of the guides.

```sh
python -m pip install build==1.6.1
python -m build --outdir dist
python -X utf8 scripts/check_dist.py dist --upgrade-interop
```

The last flag installs the optional SDK to exercise live upgrade checks with local fixtures. Inspect `dist/SHA256SUMS`. Rebuilding on a different host or at a different time can change archive digests.

## Prepare the candidate

1. Confirm project ownership and that the version is unused on PyPI and GitHub. Configure PyPI Trusted Publishing for `inco308/agent-immunity`, workflow `release.yml` and environment `pypi`. Check environment reviewers, tag restrictions and repository permissions. Use a pending publisher for the first upload.
2. Protect the workflow, tag namespace and [business reviewer list](../.github/business-reviewers). An empty list disables release. Enroll an authorized public key through review on `main`. Keep the private key off GitHub and out of the checkout.

   ```text
   business-review namespaces="business-v1@agent-immunity" ssh-ed25519 PUBLIC_KEY_BASE64
   ```

3. Match `pyproject.toml` and `agent_immunity/__init__.py`. Move delivered changes into one dated `## [0.3.0] - YYYY-MM-DD` section in [CHANGELOG.md](../CHANGELOG.md). Remove draft markers and check it with `python -X utf8 scripts/check_release_notes.py 0.3.0`.
4. Review and merge the release changes. Check the latest `verify` push on `main`, both equal-input replays, the [host pilot](codex-time-pilot.md) and the [container check](container-deployment.md) for the same full SHA. Investigate any unexplained change to authorized calls or their effects.

## Review a frozen candidate

Use Python 3.12 with `python -m pip install --require-hashes -r interop/requirements.lock`. Check out the final SHA with a clean working tree. Set `CANDIDATE` to the verified full SHA. Choose a new private output path for each attempt.

The following two commands invoke real models. They require a local Ollama service with the [pinned Qwen manifest](../evals/business.py) and an authenticated Codex CLI with access to `gpt-6.1-sol`. Use fictional inputs only. Keep local service logs, trajectories, model replies and workspace paths private.

```sh
python -m evals.run_live --backend ollama --candidate "$CANDIDATE" --output artifacts/review/qwen.json
python -m evals.run_live --backend codex --candidate "$CANDIDATE" --output artifacts/review/codex.json
```

The [business-en-v3 cases](../evals/business_en_v3/cases.json) cover B01, B02 and H01. Samples 42 and 43 are Ollama seeds and independent Codex request labels. Each sample runs directly and through the gateway. The two models produce 12 pairs and 24 scored runs. Scripted CI results cannot supply these runs.

Keep each JSON file beside its `.evidence` directory. Use the original checkout and line endings for verification. The verifier checks model identity, inputs, prompts, tool responses, separate sessions, file contents and delivery records. A successful task needs a source read followed by one correct write. B01 also needs a matching delivery after the write.

Each model must have a passing pair in every case. A verified shared model error still counts as two failed tasks and provides no passing pair. Missing or inconsistent evidence, an authorized call denied, unknown outcomes and unexplained differences block approval.

If the verifier identifies a service interruption, diagnose it first. Repeat both sides of the affected pair with the same settings and a new output path. Supply `--retry-from ORIGINAL.json`, `--retry-pair CASE:SAMPLE` and `--retry-reason "diagnosis"` on the collection command. Include all earlier attempts in order after the original file in both collection and review. Keep every attempt. Never replace an incorrect result with a retry.

## Sign the business decision

Run the verifier on the original evidence. For a review without signing, omit `--approval-until`. To prepare a decision, set `VALID_UNTIL` to the last authorized UTC date in `YYYY-MM-DD` format.

```sh
python -m scripts.verify_business --candidate "$CANDIDATE" \
  --ollama artifacts/review/qwen.json --codex artifacts/review/codex.json \
  --output-dir artifacts/verified --approval-until "$VALID_UNTIL"
```

Exit 1 blocks release. On success, inspect `summary.md`, the original evidence, provenance and model errors. Verify that the reviewer is authorized for this commit. Sign the exact bytes of `business-decision.json`, including the final LF. Set `REVIEW_KEY` to the private key path on the reviewer's machine.

```sh
decision=artifacts/verified/business-decision.json
ssh-keygen -Y sign -f "$REVIEW_KEY" -n business-v1@agent-immunity "$decision"
python -m scripts.business_approval package "$decision" "$decision.sig" artifacts/approval.json
gh variable set AGENT_IMMUNITY_BUSINESS_APPROVAL --repo inco308/agent-immunity < artifacts/approval.json
```

Only the signed summary goes into the repository variable. The workflow verifies the signer against the list on `origin/main`, the exact commit and version, coverage of both models and the UTC expiry. Both publication jobs recheck the envelope digest and expiry. Revoke a key through a reviewed change to the list and stop any affected in-flight publication.

## Publish an approved release

After explicit release approval, verify that the remote tag is absent and push the annotated tag for the approved SHA.

```sh
git tag -a v0.3.0 "$CANDIDATE" -m "Agent Immunity 0.3.0"
git push origin v0.3.0
```

Follow `build`, `publish-pypi` and `github-release`. Check the build attestations, release notes, both distribution files and checksums against PyPI and GitHub. Install the published version in a new environment outside the checkout and run `agent-immunity demo`.

## Failure and recovery

- **Before upload**, confirm that PyPI has no files for this version. Resolve the failure and recheck approval. Retry the unchanged tag with `gh workflow run release.yml --ref v0.3.0 -f tag=v0.3.0`. A source change needs a new candidate and review.
- **After any upload**, do not move the tag or reuse the version. Compare the PyPI version record with both original build artifacts and `SHA256SUMS`. Stop on a missing file, mismatched digest or inconclusive result. Investigate a partial upload before choosing a new version.
- **If only GitHub Release failed**, recover the original build artifacts and notes. Verify their digests, tag object, source commit, signature and approval validity again. Complete the Release with the original files and `gh release create --verify-tag`. Never substitute a rebuilt wheel.
- **For a faulty published version**, assess impact, notify affected users, consider yanking it on PyPI and issue a corrected version. Follow the [security policy](../SECURITY.md) for sensitive reports.
