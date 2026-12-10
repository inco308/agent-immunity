"""在临时目录运行发行工作流中的实际检查脚本，不访问网络或真实 Git 仓库。"""

import os
import re
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from tests.support import temporary_directory

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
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
    step = text.split(f"      - name: {name}\n", 1)[1]
    step = re.split(r"(?m)^ {0,6}\S", step, maxsplit=1)[0]
    return textwrap.dedent(step.split("        run: |\n", 1)[1])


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

    def check_step(self, script, allowed, **overrides):
        env = dict(os.environ, RELEASE_TAG="v0.3.0", RELEASE_VERSION="0.3.0",
                   GITHUB_SHA=SHA, GITHUB_REPOSITORY="example/project", HEAD_SHA=SHA,
                   BUILT_TAG=OTHER, CURRENT_TAG=OTHER, TAG_SHA=SHA, TAG_TYPE="tag", ANCESTOR_EXIT="0", CI_ROW=CI,
                   API_EXIT="0", HTTP_STATUS="404", CURL_EXIT="0")
        env.update(overrides)
        with temporary_directory() as cwd:
            result = subprocess.run([self.bash, "--noprofile", "--norc", "-eo", "pipefail", "-s"],
                                    input=(STUBS + script).encode(), cwd=cwd, env=env,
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
        self.check_step(script, False, API_EXIT="1")
        self.check_step(script, False, CURRENT_TAG="", BUILT_TAG="")

    def test_only_confirmed_missing_version_can_publish(self):
        script = step_script("确认该版本尚未发布到 PyPI")
        for status, code in (("404", "0"), ("200", "0"), ("503", "0"), ("000", "7"), ("404", "28")):
            with self.subTest(status=status, code=code):
                self.check_step(script, (status, code) == ("404", "0"), HTTP_STATUS=status, CURL_EXIT=code)
