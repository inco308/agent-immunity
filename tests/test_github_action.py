"""action.yml 的导入隔离、step summary 转义和基线模式的失败阈值。

composite action 的步骤不会被仓库自己的 CI 执行，所以这里把脚本原样抽出来运行：
summary 那段是 heredoc 里的 Python，gate 那段是 bash（宿主没有可用的 bash 时跳过）。
"""

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import unittest
import venv
from pathlib import Path
from unittest import mock

from tests.support import temporary_directory

ACTION = Path(__file__).resolve().parents[1] / "action.yml"
GATE = "Apply fail-on gate"
CHECK = "Check policy against upstream catalog"


def runner_bash():
    # Windows 的 bash.exe 可能是 WSL 启动器，优先使用能访问宿主路径的 Git Bash。
    if os.name == "nt" and (git := shutil.which("git")):
        bash = Path(git).parents[1] / "bin/bash.exe"
        if bash.is_file():
            return str(bash)
    return shutil.which("bash")


BASH = runner_bash()
RUNNER = [BASH, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c"]


def summary_source():
    """heredoc 里的 Python；YAML 块标量会去掉缩进，这里用 dedent 还原。"""
    text = ACTION.read_text(encoding="utf-8")
    body = text.split("<<'PY'", 1)[1].split("\n", 1)[1]
    return textwrap.dedent(body.split("\n        PY\n", 1)[0])


def step_script(name):
    text = ACTION.read_text(encoding="utf-8")
    step = text.split(f"- name: {name}", 1)[1].split("\n    - name:", 1)[0]
    return textwrap.dedent(step.split("run: |", 1)[1])


def unescaped_specials(line):
    """行内没有被反斜杠转义的 Markdown 特殊字符；竖线由 unescaped_pipes 单独核对。"""
    return re.findall(r"(?<!\\)[\[\]()`!<>]", line)


def unescaped_pipes(line):
    return len(re.findall(r"(?<!\\)\|", line))


class StepSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.report = Path(self.temporary.name) / "report.json"

    def render(self, report, mode="policy", baseline_fail_on="review"):
        self.report.write_text(json.dumps(report), encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(sys, "argv", ["python", str(self.report), mode]))
            stack.enter_context(mock.patch.dict(os.environ, {"AI_BASELINE_FAIL_ON": baseline_fail_on}))
            stack.enter_context(contextlib.redirect_stdout(stdout))
            exec(compile(summary_source(), "action-summary", "exec"), {"__name__": "__main__"})
        return stdout.getvalue()

    def test_hostile_names_cannot_break_out_of_a_table_cell(self):
        hostile = "t](https://evil.invalid) ![i](https://evil.invalid/x.png) `c` | x\nrow"
        output = self.render({
            "schema_version": 1, "scope": "policy", "status": "review", "registered_tools": 1,
            "hidden_tools": None,
            "findings": [{"code": "TOOL_MISSING", "severity": "error", "tool": hostile,
                          "field": "f", "message": "m"}],
        })
        rows = [line for line in output.splitlines() if line.startswith("| ")]
        # 换行不能冲出表格行：表头、分隔行与一条数据行。
        self.assertEqual(len(rows), 3)
        for row in rows:
            # 八个列：行首行尾各一个竖线，加七个分隔符。
            self.assertEqual(unescaped_pipes(row), 9, row)
        self.assertIn("https", rows[2])
        self.assertIn("x row", rows[2])
        for row in rows:
            self.assertEqual(unescaped_specials(row), [], row)
        # 不可信文本不能打开代码跨度：GFM 在代码跨度内不处理反斜杠转义，
        # 因此全文不能出现未转义的反引号。
        self.assertEqual(re.findall(r"(?<!\\)`", output), [])

    def test_hostile_threshold_cannot_break_out_of_an_inline_slot(self):
        output = self.render({
            "schema_version": 1, "scope": "policy", "status": "review", "registered_tools": 1,
            "hidden_tools": None,
            "comparison": {"scope": "s", "status": "compared", "not_compared": []},
            "findings": [],
        }, mode="baseline", baseline_fail_on="`x` ![i](https://evil.invalid/x.png) | y")
        line = next(item for item in output.splitlines() if "Fails this job at" in item)
        self.assertEqual(unescaped_specials(line), [], line)
        self.assertEqual(unescaped_pipes(line), 0, line)

    def test_baseline_comparison_and_capabilities_are_visible(self):
        output = self.render({
            "schema_version": 1, "scope": "policy", "status": "review", "registered_tools": 1,
            "hidden_tools": None,
            "comparison": {"scope": "added_tools_capabilities", "status": "compared",
                           "not_compared": ["output_untrusted：当前只写入污点标记"]},
            "findings": [{"code": "POLICY_EXEC_ARGUMENTS_ADDED", "severity": "review", "tool": "run",
                          "capabilities": ["execute"], "count": 2, "message": "m"},
                         {"code": "POLICY_INVALID", "severity": "error", "policy_role": "baseline",
                          "message": "m"}],
        }, mode="baseline", baseline_fail_on="never")
        self.assertIn("Baseline comparison", output)
        self.assertIn("Capabilities", output)
        self.assertIn("execute", output)
        self.assertIn("Not compared:", output)
        self.assertIn("untrusted", output)
        self.assertIn("never", output)
        # 只报条数的诊断必须在摘要里给出条数与策略角色，否则读者看不到报告里已有的信息。
        # 诊断码里的下划线会被转义，因此按不含标点的片段定位这一行。
        row = next(line for line in output.splitlines() if "EXEC" in line)
        self.assertIn("Count", output)
        self.assertIn("| 2 |", row)
        self.assertIn("baseline", output)

    def test_unreadable_report_says_so_instead_of_rendering_nothing(self):
        self.report.write_text("not json", encoding="utf-8")
        stdout = io.StringIO()
        with mock.patch.object(sys, "argv", ["python", str(self.report), "policy"]), \
                contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as caught:
            exec(compile(summary_source(), "action-summary", "exec"), {"__name__": "__main__"})
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("no JSON report", stdout.getvalue())


class CheckStepTests(unittest.TestCase):
    def test_all_python_commands_use_isolated_mode(self):
        # 安装探测、两种安装来源、CLI、报告读取和摘要均在调用方的目录下启动。
        for step in ("Install agent-immunity", CHECK, "Write step summary"):
            commands = re.findall(r"\bpython ([-\w]+)", step_script(step))
            self.assertTrue(commands, step)
            self.assertEqual(set(commands), {"-I"}, step)

    @unittest.skipUnless(BASH, "需要 bash 执行 action 步骤")
    def test_untrusted_checkout_cannot_replace_checker_or_json(self):
        with temporary_directory() as root:
            work = Path(root) / "untrusted"
            work.mkdir()
            probe = subprocess.run([*RUNNER, "test -x " + shlex.quote(Path(sys.executable).as_posix())],
                                   cwd=work, capture_output=True, check=False)
            if probe.returncode != 0:
                self.skipTest("当前 bash 无法访问测试目录")

            # 将真实代码放进独立解释器的安装目录，无需联网或预装本项目。
            env = Path(root) / "env"
            venv.create(env, with_pip=False)
            python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            purelib = subprocess.check_output(
                [str(python), "-I", "-X", "utf8", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                encoding="utf-8").strip()
            shutil.copytree(ACTION.parent / "agent_immunity", Path(purelib) / "agent_immunity",
                            ignore=shutil.ignore_patterns("__pycache__"))

            (work / "agent_immunity").mkdir()
            (work / "agent_immunity" / "__init__.py").touch()
            (work / "agent_immunity" / "doctor.py").write_text(
                """print('{"status":"pass","findings":[]}')""", encoding="utf-8")
            (work / "json.py").write_text("raise RuntimeError('shadow json')", encoding="utf-8")
            policy = {"version": 1, "workspace": ".", "tools": {"run": {
                "capabilities": ["execute", "compute"], "parameters": {}, "allowed_arguments": [{}]}}}
            (work / "old.json").write_text(json.dumps(policy), encoding="utf-8")
            policy["tools"]["run"] = {"capabilities": ["compute"], "parameters": {}}
            (work / "new.json").write_text(json.dumps(policy), encoding="utf-8")
            script = f'python() {{ {shlex.quote(python.as_posix())} "$@"; }}\n' + step_script(CHECK)
            script += '\nexport AI_REPORT="$report" AI_MODE="$mode"\n' + step_script("Write step summary")
            # GitHub 显式 shell: bash 会启用 -e。非零诊断也必须先写报告和输出，再交给门禁。
            for candidate, status, code in [("new.json", "review", 2), ("missing.json", "error", 1),
                                            ("old.json", "pass", 0)]:
                with self.subTest(status=status):
                    result = subprocess.run([*RUNNER, script], cwd=work, capture_output=True,
                                            text=True, encoding="utf-8", errors="replace", check=False,
                                            env=dict(os.environ, PYTHONPATH=str(work), AI_POLICY=candidate,
                                                     AI_BASELINE="old.json", AI_CATALOG="", AI_PREVIOUS_CATALOG="",
                                                     AI_EXTRA_ARGS="", RUNNER_TEMP="../temp", GITHUB_OUTPUT=status,
                                                     GITHUB_STEP_SUMMARY=status + ".md"))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    lines = (work / status).read_text(encoding="utf-8").splitlines()
                    outputs = dict(line.split("=", 1) for line in lines)
                    self.assertEqual(outputs["status"], status)
                    self.assertEqual(outputs["cli-exit"], str(code))
                    report = json.loads((work / outputs["report"]).read_text(encoding="utf-8"))
                    self.assertEqual(report["status"], status)
                    self.assertEqual(outputs["findings-count"], str(len(report["findings"])))
                    summary = (work / (status + ".md")).read_text(encoding="utf-8")
                    self.assertIn(status, summary)
                    if status == "review":
                        self.assertIn(r"POLICY\_CAPABILITIES\_REMOVED", summary)

    def test_baseline_and_previous_catalog_are_refused_together(self):
        script = step_script(CHECK)
        self.assertIn('if [ -n "$AI_BASELINE" ] && [ -n "$AI_PREVIOUS_CATALOG" ]; then', script)
        self.assertIn("mode=baseline", script)
        self.assertIn('--baseline "$AI_BASELINE"', script)


@unittest.skipUnless(BASH, "需要 bash 才能执行 action 的 gate 步骤")
class FailOnGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.report = Path(self.temporary.name) / "report.json"
        self.report.write_text("{}", encoding="utf-8")
        probe = subprocess.run([*RUNNER, f"test -s {shlex.quote(str(self.report))}"],
                               check=False, capture_output=True)
        if probe.returncode != 0:
            self.skipTest("当前 bash 看不到宿主临时目录（可能是 WSL）")

    def gate(self, **overrides):
        values = {"AI_MODE": "policy", "AI_STATUS": "pass", "AI_CLI_EXIT": "0",
                  "AI_FAIL_ON": "error", "AI_BASELINE_FAIL_ON": "review",
                  "AI_REPORT": str(self.report)}
        values.update({key: str(value) for key, value in overrides.items()})
        # 不依赖宿主 bash 是否继承 Windows 环境变量，直接在脚本前导出。
        exports = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in values.items())
        return subprocess.run([*RUNNER, exports + step_script(GATE)], check=False,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_loosened_policy_fails_the_job_by_default_in_baseline_mode(self):
        # 比较诊断全是 review 严重度；沿用 fail-on: error 会让放宽的授权永远不阻断。
        result = self.gate(AI_MODE="baseline", AI_STATUS="review")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("status review", result.stdout)

    def test_baseline_threshold_is_honoured(self):
        self.assertEqual(self.gate(AI_MODE="baseline", AI_STATUS="review",
                                   AI_BASELINE_FAIL_ON="never").returncode, 0)
        self.assertEqual(self.gate(AI_MODE="baseline", AI_STATUS="review",
                                   AI_BASELINE_FAIL_ON="error").returncode, 0)
        self.assertEqual(self.gate(AI_MODE="baseline", AI_STATUS="pass").returncode, 0)
        self.assertEqual(self.gate(AI_MODE="baseline", AI_STATUS="review",
                                   AI_BASELINE_FAIL_ON="bogus").returncode, 1)

    def test_other_modes_keep_the_fail_on_threshold(self):
        self.assertEqual(self.gate(AI_STATUS="review", AI_FAIL_ON="error").returncode, 0)
        self.assertEqual(self.gate(AI_STATUS="review", AI_FAIL_ON="review").returncode, 1)
        self.assertEqual(self.gate(AI_STATUS="error", AI_FAIL_ON="error").returncode, 1)
        self.assertEqual(self.gate(AI_STATUS="surprise").returncode, 1)

    def test_missing_report_always_fails(self):
        self.report.unlink()
        self.assertEqual(self.gate(AI_MODE="baseline", AI_STATUS="pass").returncode, 1)


if __name__ == "__main__":
    unittest.main()
