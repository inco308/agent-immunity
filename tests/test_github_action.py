"""action.yml 里两段脚本的行为：step summary 的转义，以及基线模式的失败阈值。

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
from pathlib import Path
from unittest import mock

from tests.support import temporary_directory

ACTION = Path(__file__).resolve().parents[1] / "action.yml"
GATE = "Apply fail-on gate"
CHECK = "Check policy against upstream catalog"


def summary_source():
    """heredoc 里的 Python；YAML 块标量会去掉缩进，这里用 dedent 还原。"""
    text = ACTION.read_text(encoding="utf-8")
    body = text.split("<<'PY'", 1)[1].split("\n", 1)[1]
    return textwrap.dedent(body.split("\n        PY\n", 1)[0])


def step_script(name):
    text = ACTION.read_text(encoding="utf-8")
    return textwrap.dedent(text.split(f"- name: {name}", 1)[1].split("run: |", 1)[1])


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
    def test_baseline_and_previous_catalog_are_refused_together(self):
        script = step_script(CHECK)
        self.assertIn('if [ -n "$AI_BASELINE" ] && [ -n "$AI_PREVIOUS_CATALOG" ]; then', script)
        self.assertIn("mode=baseline", script)
        self.assertIn('--baseline "$AI_BASELINE"', script)


@unittest.skipUnless(shutil.which("bash"), "需要 bash 才能执行 action 的 gate 步骤")
class FailOnGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.report = Path(self.temporary.name) / "report.json"
        self.report.write_text("{}", encoding="utf-8")
        probe = subprocess.run(["bash", "-c", f"test -s {shlex.quote(str(self.report))}"],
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
        return subprocess.run(["bash", "-c", exports + step_script(GATE)], check=False,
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
