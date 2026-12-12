"""Run the release workflow checks in temporary directories with stub Git, GitHub and HTTP responses."""

from contextlib import nullcontext
from hashlib import sha256
import os
import re
import shutil
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from scripts.check_release_notes import release_notes
from tests.support import temporary_directory

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
NOTES = WORKFLOW.parents[2] / "scripts/check_release_notes.py"
SHA = "a" * 40
OTHER = "b" * 40
CI = f"main push {SHA} completed success"
STUBS = r"""
git() {
    case "$*" in
        "rev-parse HEAD") echo "$HEAD_SHA" ;;
        "rev-parse refs/tags/$RELEASE_TAG^{commit}") echo "$TAG_SHA" ;;
        "cat-file -t refs/tags/$RELEASE_TAG") echo "$TAG_TYPE" ;;
        "merge-base --is-ancestor HEAD refs/remotes/origin/main") return "$ANCESTOR_EXIT" ;;
        *) echo "Unexpected git command $*" >&2; return 99 ;;
    esac
}
gh() {
    if [[ $2 == "repos/$GITHUB_REPOSITORY/git/ref/tags/$RELEASE_TAG" ]]; then
        echo "$CURRENT_TAG"
        return "$API_EXIT"
    fi
    local runs="repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs"
    [[ $1 == api && $2 == "$runs?branch=main&event=push&head_sha=$HEAD_SHA&per_page=1" && $3 == --jq ]] || return 99
    echo "$CI_ROW"
    return "$API_EXIT"
}
curl() {
    [[ $* == *"https://pypi.org/pypi/agent-immunity/$RELEASE_VERSION/json"* ]] || return 99
    printf '%s' "$HTTP_STATUS"
    return "$CURL_EXIT"
}
"""


def step_script(name):
    text = WORKFLOW.read_text(encoding="utf-8")
    step = re.split(rf"(?m)^      (?:- |  )name: {re.escape(name)}\n", text, maxsplit=1)[1]
    step = re.split(r"(?m)^ {0,6}\S", step, maxsplit=1)[0]
    return textwrap.dedent(step.split("        run: |\n", 1)[1])


def write_package_manifest(wheel, source, extra_line=b""):
    manifest = wheel.with_name("SHA256SUMS")
    lines = "".join(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (wheel, source))
    manifest.write_bytes(lines.encode("ascii") + extra_line)
    return sha256(manifest.read_bytes()).hexdigest()


def package_files(directory):
    dist = Path(directory) / "dist"
    dist.mkdir()
    wheel = dist / "agent_immunity-0.3.0-py3-none-any.whl"
    source = dist / "agent_immunity-0.3.0.tar.gz"
    wheel.write_bytes(b"wheel")
    source.write_bytes(b"source")
    return wheel, source


class ReleaseGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bash = "bash"
        if os.name == "nt":
            git = shutil.which("git")
            bash = Path(git).parents[1] / "bin/bash.exe" if git else None
            if not bash or not bash.is_file():
                raise unittest.SkipTest("Git Bash is unavailable")
            cls.bash = str(bash)

    def check_step(self, script, allowed, *, cwd=None, **overrides):
        env = dict(os.environ, RELEASE_TAG="v0.3.0", RELEASE_VERSION="0.3.0",
                   GITHUB_SHA=SHA, GITHUB_REPOSITORY="example/project", HEAD_SHA=SHA,
                   BUILT_TAG=OTHER, CURRENT_TAG=OTHER, TAG_SHA=SHA, TAG_TYPE="tag", ANCESTOR_EXIT="0", CI_ROW=CI,
                   API_EXIT="0", HTTP_STATUS="404", CURL_EXIT="0")
        env.update(overrides)
        with (temporary_directory() if cwd is None else nullcontext(cwd)) as workdir:
            result = subprocess.run([self.bash, "--noprofile", "--norc", "-eo", "pipefail", "-s"],
                                    input=(STUBS + script).encode(), cwd=workdir, env=env,
                                    capture_output=True, timeout=15, check=False)
        self.assertEqual(result.returncode == 0, allowed, result.stdout + result.stderr)

    def test_workflow_must_run_from_the_requested_release_tag(self):
        script = step_script("Verify the workflow is running from the release tag")
        self.check_step(script, True, GITHUB_REF="refs/tags/v0.3.0")
        self.check_step(script, False, GITHUB_REF="refs/heads/v0.3.0")
        self.check_step(script, False, GITHUB_REF="refs/tags/v0.2.0")
        self.check_step(script, False, GITHUB_REF="refs/tags/test", RELEASE_TAG="test")

    def test_only_successful_main_push_for_the_tagged_commit(self):
        script = step_script("Verify the main commit and CI result")
        self.check_step(script, True)
        for case in ({"CI_ROW": CI.replace("success", "failure")},
                     {"CI_ROW": f"main push {SHA} in_progress null"},
                     {"CI_ROW": ""}, {"CI_ROW": CI.replace("main", "feature")},
                     {"CI_ROW": CI.replace("push", "pull_request")},
                     {"CI_ROW": CI.replace(SHA, OTHER)}, {"API_EXIT": "1"},
                     {"GITHUB_SHA": OTHER}, {"TAG_SHA": OTHER},
                     {"ANCESTOR_EXIT": "1"}, {"TAG_TYPE": "commit"}):
            with self.subTest(case=case):
                self.check_step(script, False, **case)

    def test_approval_does_not_authorize_a_replaced_tag(self):
        script = step_script("Verify the remote annotated tag before publication")
        self.check_step(script, True)
        self.check_step(script, False, CURRENT_TAG=SHA)
        self.check_step(script, False, CURRENT_TAG="")
        self.check_step(script, False, API_EXIT="1")
        self.check_step(script, False, CURRENT_TAG="", BUILT_TAG="")

    def test_approval_must_still_match_at_publication(self):
        # Bash 3.2 may continue after a failed compound command even with errexit.
        # Append a successful command so an implicit exit status cannot protect the test.
        step = step_script("Recheck business approval digest and expiry")
        scripts = (step, "set +e\n" + step + "\ntrue\n")
        value = '{"signed":"test envelope"}'
        valid = {"BUSINESS_APPROVAL": value, "EXPECTED_APPROVAL": sha256(value.encode()).hexdigest(),
                 "APPROVAL_EXPIRES": "4102444800"}
        for script in scripts:
            self.check_step(script, True, **valid)
            for change in ({"BUSINESS_APPROVAL": ""}, {"BUSINESS_APPROVAL": value + " "},
                           {"EXPECTED_APPROVAL": "a" * 64}, {"EXPECTED_APPROVAL": ""},
                           {"APPROVAL_EXPIRES": ""}, {"APPROVAL_EXPIRES": "1"}, {"APPROVAL_EXPIRES": "2+4102444800"}):
                with self.subTest(change=change):
                    self.check_step(script, False, **{**valid, **change})
            for fail in ("date() { return 1; }", "date() { echo invalid; }",
                         "sha256sum() { return 1; }; shasum() { return 1; }"):
                with self.subTest(failure=fail):
                    self.check_step(fail + "\n" + script, False, **valid)

    def test_signed_decision_required_before_build_and_both_publishers(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        build, rest = workflow.split("  publish-pypi:", 1)
        pypi, github = rest.split("  github-release:", 1)
        verify = "python -B -X utf8 -m scripts.business_approval check"
        self.assertEqual(workflow.count(verify), 1)
        self.assertLess(build.index("Verify the main commit and CI result"), build.index(verify))
        self.assertLess(build.index(verify), build.index("Install the build frontend"))
        self.assertEqual(workflow.count("vars.AGENT_IMMUNITY_BUSINESS_APPROVAL"), 2)
        self.assertIn("steps.business.outputs.approval_sha256", build)
        self.assertIn("steps.business.outputs.expires_at", build)
        self.assertIn("needs.build.outputs.approval_sha256", pypi)
        self.assertIn("needs.build.outputs.approval_expires", pypi)
        self.assertLess(pypi.index("- &verify-business-window"), pypi.index("pypa/gh-action-pypi-publish@"))
        self.assertLess(github.index("- *verify-business-window"), github.index("gh release create"))
        self.assertNotIn("continue-on-error", workflow)

    def test_only_confirmed_missing_version_can_publish(self):
        script = step_script("Check that the PyPI version is available")
        for status, code in (("404", "0"), ("200", "0"), ("503", "0"), ("000", "7"), ("404", "28")):
            with self.subTest(status=status, code=code):
                self.check_step(script, (status, code) == ("404", "0"), HTTP_STATUS=status, CURL_EXIT=code)

    def test_downloaded_packages_and_manifest_must_match_build(self):
        script = step_script("Verify the downloaded distribution files")
        with temporary_directory() as directory:
            wheel, source = package_files(directory)
            digest = write_package_manifest(wheel, source)
            self.check_step(script, True, cwd=directory, DIST_SHA256=digest)

            extra = wheel.with_name(".extra")
            extra.touch()
            self.check_step(script, False, cwd=directory, DIST_SHA256=digest)
            extra.unlink()

            source.unlink()
            self.check_step(script, False, cwd=directory, DIST_SHA256=digest)
            source.write_bytes(b"source")

            wheel.write_bytes(b"modified")
            self.check_step(script, False, cwd=directory, DIST_SHA256=digest)
            write_package_manifest(wheel, source)
            self.check_step(script, False, cwd=directory, DIST_SHA256=digest)

    def test_malformed_manifest_line_fails_even_with_matching_build_digest(self):
        with temporary_directory() as directory:
            wheel, source = package_files(directory)
            digest = write_package_manifest(wheel, source, extra_line=b"malformed checksum entry\n")
            self.check_step(step_script("Verify the downloaded distribution files"), False, cwd=directory, DIST_SHA256=digest)

    def test_downloaded_notes_must_match_gate_digest(self):
        script = step_script("Verify the release notes digest")
        with temporary_directory() as directory:
            notes = Path(directory) / "release-notes.md"
            notes.write_bytes(b"Verified notes.")
            env = {"RUNNER_TEMP": Path(directory).as_posix(), "NOTES_SHA256": sha256(notes.read_bytes()).hexdigest()}
            self.check_step(script, True, **env)
            notes.write_bytes(b"changed")
            self.check_step(script, False, **env)


class ReleaseNotesTests(unittest.TestCase):
    def test_draft_markers_are_rejected_in_both_languages(self):
        title = "## [0.3.0] - 2026-12-10\n"
        for marker in ("Pending release", "Release pending", "**Not yet** released", "Not yet\npublished",
                       "Unreleased", "### Pending", "- **DRAFT**", "Draft release notes", "Status: DRAFT",
                       "DRAFT: awaiting approval", "To be released", "TBD", "### 草稿", "草稿：", "未发布",
                       "发布状态：待定", "待**发**布", "尚未\n发布"):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                release_notes(title + "- Fixed a regression.\n" + marker, "0.3.0")
        notes = "Fixed reporting for pending tool calls and policy drafts.\n"
        self.assertEqual(release_notes(title + notes, "0.3.0"), notes)

    def test_compatibility_anchors_cannot_substitute_for_notes(self):
        title = "## [0.3.0] - 2026-12-10\n"
        anchors = '<a name="新增"></a>\n\n### Added\n\n<a id="sample"></a>\n<!-- comment -->\n'
        with self.assertRaises(ValueError):
            release_notes(title + anchors, "0.3.0")
        body = anchors + "Fixed the report.\n"
        self.assertEqual(release_notes(title + body, "0.3.0"), body)

    def test_only_requested_release_body_is_extracted(self):
        changelog = ("## [Unreleased]\r\nPending release\r\n## [0.3.0rc1] - 2028-02-29\r\n\r\n"
                     "### Added\r\n\r\n- First item\r\n- Second item\r\n## [0.2.0] - 待发布\r\n尚未发布")
        self.assertEqual(release_notes(changelog, "0.3.0rc1"), "### Added\n\n- First item\n- Second item\n")
        self.assertEqual(release_notes("## [0.3.0] - 2026-12-10\nNotes\n[Unreleased]: url", "0.3.0"), "Notes\n")

    def test_missing_ambiguous_or_draft_sections_fail(self):
        title = "## [0.3.0] - 2026-12-10\n"
        for changelog in (
            "## [0.3.01] - 2026-12-10\nNotes", "### [0.3.0] - 2026-12-10\nNotes",
            "## [0.3.0] - 待发布\nNotes", "## [0.3.0] - Pending release\nNotes", "## [0.3.0] - 2026-02-29\nNotes",
            "## [0.3.0] - 2026-12-10 Draft\nNotes", title + "Notes\n" + title + "More notes",
            title + "Notes\n## [0.3.0] - 待发布", title + "  ", title + "### Added\n<!-- TODO -->",
            title + "**尚未发布。**\n- Notes", title + "- Notes\n仍然**待发布**",
            title + "- Notes\n尚未\n发布", title + "## [0.2.0] - 2026-01-01\nOlder notes",
        ):
            with self.subTest(changelog=changelog), self.assertRaises(ValueError):
                release_notes(changelog, "0.3.0")

    def test_cli_checks_before_creating_artifact(self):
        with temporary_directory() as directory:
            log = Path(directory) / "CHANGELOG.md"
            notes = log.with_name("release-notes.md")
            cmd = [sys.executable, "-X", "utf8", str(NOTES), "0.3.0", "--output", str(notes)]
            log.write_text("## [0.3.0] - 2026-12-10\n仍待发布", encoding="utf-8")
            failed = subprocess.run(cmd, cwd=directory, capture_output=True, check=False, timeout=10)
            self.assertEqual(failed.returncode, 1)
            self.assertFalse(notes.exists())
            log.write_text("## [0.3.0] - 2026-12-10\nRésumé", encoding="utf-8")
            passed = subprocess.run(cmd, cwd=directory, capture_output=True, check=True, timeout=10)
            self.assertEqual(notes.read_bytes(), "Résumé\n".encode())
            self.assertEqual(passed.stdout.decode().strip(), sha256(notes.read_bytes()).hexdigest())

    def test_publishers_recheck_tag_object_after_artifact_checks(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        pypi, github = workflow.split("  github-release:", 1)
        self.assertIn("BUILT_TAG: ${{ needs.build.outputs.tag_object }}", pypi)
        self.assertLess(pypi.index("mkdir upload"), pypi.index("- &verify-tag-object"))
        self.assertLess(pypi.index("- &verify-tag-object"), pypi.index("pypa/gh-action-pypi-publish@"))
        self.assertLess(github.index("Verify the release notes digest"), github.index("- *verify-tag-object"))
        self.assertLess(github.index("- *verify-tag-object"), github.index("gh release create"))

    def test_both_publishers_check_dist_before_upload(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        pypi, github = workflow.split("  github-release:", 1)
        self.assertLess(pypi.index("  publish-pypi:"), pypi.index("- &verify-dist"))
        self.assertLess(pypi.index("- &verify-dist"), pypi.index("mkdir upload"))
        self.assertLess(github.index("- *verify-dist"), github.index("gh release create"))

    def test_workflow_checks_once_before_any_publication(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        check = "scripts/check_release_notes.py"
        self.assertEqual(workflow.count(check), 1)
        self.assertIn(check, step_script("Check the tag, package versions and release notes"))
        for action in ("actions/attest-build-provenance@", "actions/upload-artifact@",
                       "pypa/gh-action-pypi-publish@", "gh release create"):
            self.assertLess(workflow.index(check), workflow.index(action))
        self.assertEqual(workflow.count("name: release-notes\n"), 2)
        self.assertLess(workflow.index("Verify the release notes digest"), workflow.index("gh release create"))
        self.assertIn('--notes-file "$RUNNER_TEMP/release-notes.md"', workflow)
