# Pull request

<!--
You can open issues and PRs, discuss changes and review code in English or Chinese.
Before merge, the author or a maintainer supplies an English PR title and the English summary
below. Use English for the first line of each new commit message.
If the change adds a policy field, an API or an entry point, link the issue opened for it.
-->

## English summary

- **Change** — <!-- What changed? Link the issue, if applicable. -->
- **Impact** — <!-- Who is affected and how? For a policy change, name the capability and destination. -->
- **Validation** — <!-- Which check did you run, and what did you observe? Note any checks still pending. -->

## Additional details

<!-- Optional. English or Chinese is welcome here and in the review discussion. -->

## Checklist

- [ ] `./verify.sh` (POSIX) or `powershell -ExecutionPolicy Bypass -File .\verify.ps1` (Windows)
      passes locally, with no filtered/skipped reruns hiding a failure.
- [ ] A new or changed capability ships with a **positive / normal-path case** (the ordinary good
      call still works).
- [ ] The same capability ships with **at least one negative or failure case** (the check fires, or
      the failure path closes the session instead of guessing).
- [ ] Docs are updated: the page under `docs/` that describes this behaviour, and `README.md`
      tables/counts if a dataset case changed them.
- [ ] Boundary statements are unchanged **or strengthened** — nothing in `SECURITY.md`, `docs/` or a
      docstring was softened to make the feature sound stronger.
- [ ] Any new limitation caused by this change is written down in `SECURITY.md` or the matching
      `docs/` page (say "none" in the description if there is genuinely none).
- [ ] No real credentials, tokens, customer data or full third-party tool catalogs anywhere in this
      PR — tests and fixtures use fake values only.
- [ ] `artifacts/` is untouched (it is generated output and gitignored).
- [ ] Version pins were not bumped: the action versions in `.github/workflows/` and the hashes in
      `interop/requirements.lock` are pinned for reproducibility on purpose.
- [ ] If this touches `interop/`: `python -X utf8 interop/run_e2e.py` and the interop unit tests pass
      in an environment built from `interop/requirements.lock`.

## Changelog

<!--
Add one line under `## [Unreleased]` in `CHANGELOG.md`, in the same tense as the existing entries,
and say explicitly when a change is not user-visible (docs-only, tests-only, CI-only). Anything that
alters a decision code, a policy field, a CLI option or an exit code has to be stated there — those
are the changes users must act on. Do not move entries into a version section or bump the version in
this PR: a maintainer does that when cutting a release (see `docs/releasing.md`).
-->
