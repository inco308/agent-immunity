"""Verify import isolation, Markdown summary escaping and the baseline failure threshold in action.yml.

The repository's CI tests the composite action by extracting its scripts verbatim.
The summary uses a Python heredoc. The gate tests use Bash when it is available.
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
    # Prefer Git Bash on Windows so the shell can access host paths directly.
    if os.name == "nt" and (git := shutil.which("git")):
        bash = Path(git).parents[1] / "bin/bash.exe"
        if bash.is_file():
            return str(bash)
    return shutil.which("bash")


BASH = runner_bash()
RUNNER = [BASH, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c"]


def summary_source():
    """Remove the YAML indentation to recover the Python heredoc as the runner sees it."""
    text = ACTION.read_text(encoding="utf-8")
    body = text.split("<<'PY'", 1)[1].split("\n", 1)[1]
    return textwrap.dedent(body.split("\n        PY\n", 1)[0])


def step_script(name):
    text = ACTION.read_text(encoding="utf-8")
    step = text.split(f"- name: {name}", 1)[1].split("\n    - name:", 1)[0]
    return textwrap.dedent(step.split("run: |", 1)[1])


def unescaped_specials(line):
    """Find unescaped Markdown punctuation in a line. Table delimiters are checked separately."""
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
        # Newlines in the data must leave only the header, separator and one data row.
        self.assertEqual(len(rows), 3)
        for row in rows:
            # Eight columns need seven separators and two outer pipes.
            self.assertEqual(unescaped_pipes(row), 9, row)
        self.assertIn("https", rows[2])
        self.assertIn("x row", rows[2])
        for row in rows:
            self.assertEqual(unescaped_specials(row), [], row)
        # A backtick in untrusted text must stay escaped because GFM stops interpreting
        # backslash escapes inside code spans.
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
        # An older report can contain a Chinese scope note alongside stable field names.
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
        # Keep the count and policy role from the report visible in the summary.
        # Find the row using a fragment without underscores, which Markdown escapes.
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
        # The backend probe, both install modes, CLI, report parser and summary start in the caller's directory.
        for step in ("Install agent-immunity", CHECK, "Write step summary"):
            commands = re.findall(r"\bpython ([-\w]+)", step_script(step))
            self.assertTrue(commands, step)
            self.assertEqual(set(commands), {"-I"}, step)

    @unittest.skipUnless(BASH, "Bash is required to run the action steps")
    def test_untrusted_checkout_cannot_replace_checker_or_json(self):
        with temporary_directory() as root:
            work = Path(root) / "untrusted"
            work.mkdir()
            probe = subprocess.run([*RUNNER, "test -x " + shlex.quote(Path(sys.executable).as_posix())],
                                   cwd=work, capture_output=True, check=False)
            if probe.returncode != 0:
                self.skipTest("The current Bash cannot access the test directory")

            # Use a copy of the package in an isolated interpreter without an index or an existing installation.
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
            # GitHub invokes Bash with -e. A nonzero diagnostic must still write the report and outputs before the gate runs.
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


@unittest.skipUnless(BASH, "Bash is required to run the action gate")
class FailOnGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.report = Path(self.temporary.name) / "report.json"
        self.report.write_text("{}", encoding="utf-8")
        probe = subprocess.run([*RUNNER, f"test -s {shlex.quote(str(self.report))}"],
                               check=False, capture_output=True)
        if probe.returncode != 0:
            self.skipTest("The current Bash cannot access the host temporary directory")

    def gate(self, **overrides):
        values = {"AI_MODE": "policy", "AI_STATUS": "pass", "AI_CLI_EXIT": "0",
                  "AI_FAIL_ON": "error", "AI_BASELINE_FAIL_ON": "review",
                  "AI_REPORT": str(self.report)}
        values.update({key: str(value) for key, value in overrides.items()})
        # Export the test values explicitly for shells that do not inherit the Windows environment.
        exports = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in values.items())
        return subprocess.run([*RUNNER, exports + step_script(GATE)], check=False,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_loosened_policy_fails_the_job_by_default_in_baseline_mode(self):
        # Comparison findings have review severity, so the baseline threshold must catch a widened grant.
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
