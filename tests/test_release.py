"""在临时目录运行发行工作流中的实际检查脚本，不访问网络或真实 Git 仓库。"""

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
        *) echo "未预期的 git 命令 $*" >&2; return 99 ;;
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
                raise unittest.SkipTest("未找到 Git Bash")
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
        script = step_script("确认工作流从发行标签启动")
        self.check_step(script, True, GITHUB_REF="refs/tags/v0.3.0")
        self.check_step(script, False, GITHUB_REF="refs/heads/v0.3.0")
        self.check_step(script, False, GITHUB_REF="refs/tags/v0.2.0")
        self.check_step(script, False, GITHUB_REF="refs/tags/test", RELEASE_TAG="test")

    def test_only_successful_main_push_for_the_tagged_commit(self):
        script = step_script("核对主线提交与 CI")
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
        script = step_script("上传前复核远端附注标签")
        self.check_step(script, True)
        self.check_step(script, False, CURRENT_TAG=SHA)
        self.check_step(script, False, CURRENT_TAG="")
        self.check_step(script, False, API_EXIT="1")
        self.check_step(script, False, CURRENT_TAG="", BUILT_TAG="")

    def test_only_confirmed_missing_version_can_publish(self):
        script = step_script("确认该版本尚未发布到 PyPI")
        for status, code in (("404", "0"), ("200", "0"), ("503", "0"), ("000", "7"), ("404", "28")):
            with self.subTest(status=status, code=code):
                self.check_step(script, (status, code) == ("404", "0"), HTTP_STATUS=status, CURL_EXIT=code)

    def test_downloaded_packages_and_manifest_must_match_build(self):
        script = step_script("复核下载到的发行文件")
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
            self.check_step(step_script("复核下载到的发行文件"), False, cwd=directory, DIST_SHA256=digest)

    def test_downloaded_notes_must_match_gate_digest(self):
        script = step_script("复核发行说明摘要")
        with temporary_directory() as directory:
            notes = Path(directory) / "release-notes.md"
            notes.write_bytes("已核验的说明。".encode())
            env = {"RUNNER_TEMP": Path(directory).as_posix(), "NOTES_SHA256": sha256(notes.read_bytes()).hexdigest()}
            self.check_step(script, True, **env)
            notes.write_bytes(b"changed")
            self.check_step(script, False, **env)


class ReleaseNotesTests(unittest.TestCase):
    def test_only_requested_release_body_is_extracted(self):
        changelog = ("## [Unreleased]\r\n待发布\r\n## [0.3.0rc1] - 2028-02-29\r\n\r\n"
                     "### 新增\r\n\r\n- 第一项\r\n- 第二项\r\n## [0.2.0] - 待发布\r\n尚未发布")
        self.assertEqual(release_notes(changelog, "0.3.0rc1"), "### 新增\n\n- 第一项\n- 第二项\n")
        self.assertEqual(release_notes("## [0.3.0] - 2026-12-10\n正文\n[Unreleased]: url", "0.3.0"), "正文\n")

    def test_missing_ambiguous_or_draft_sections_fail(self):
        title = "## [0.3.0] - 2026-12-10\n"
        for changelog in (
            "## [0.3.01] - 2026-12-10\n正文", "### [0.3.0] - 2026-12-10\n正文",
            "## [0.3.0] - 待发布\n正文", "## [0.3.0] - 2026-02-29\n正文",
            "## [0.3.0] - 2026-12-10 草稿\n正文", title + "正文\n" + title + "另一份",
            title + "正文\n## [0.3.0] - 待发布", title + "  ", title + "### 新增\n<!-- TODO -->",
            title + "**尚未发布。**\n- 正文", title + "- 正文\n仍然**待发布**",
            title + "- 正文\n尚未\n发布", title + "## [0.2.0] - 2026-01-01\n旧版内容",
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
            log.write_text("## [0.3.0] - 2026-12-10\n正文", encoding="utf-8")
            passed = subprocess.run(cmd, cwd=directory, capture_output=True, check=True, timeout=10)
            self.assertEqual(notes.read_bytes(), "正文\n".encode())
            self.assertEqual(passed.stdout.decode().strip(), sha256(notes.read_bytes()).hexdigest())

    def test_publishers_recheck_tag_object_after_artifact_checks(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        pypi, github = workflow.split("  github-release:", 1)
        self.assertIn("BUILT_TAG: ${{ needs.build.outputs.tag_object }}", pypi)
        self.assertLess(pypi.index("mkdir upload"), pypi.index("- &verify-tag-object"))
        self.assertLess(pypi.index("- &verify-tag-object"), pypi.index("pypa/gh-action-pypi-publish@"))
        self.assertLess(github.index("复核发行说明摘要"), github.index("- *verify-tag-object"))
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
        self.assertIn(check, step_script("核对标签、包版本与变更记录一致"))
        for action in ("actions/attest-build-provenance@", "actions/upload-artifact@",
                       "pypa/gh-action-pypi-publish@", "gh release create"):
            self.assertLess(workflow.index(check), workflow.index(action))
        self.assertEqual(workflow.count("name: release-notes\n"), 2)
        self.assertLess(workflow.index("复核发行说明摘要"), workflow.index("gh release create"))
        self.assertIn('--notes-file "$RUNNER_TEMP/release-notes.md"', workflow)
