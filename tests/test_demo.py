"""Run the demo with real proxy and upstream processes. The tests require neither a network connection nor Node.js."""
import contextlib
import io
import json
from pathlib import Path
import re
import shutil
import unittest
from unittest.mock import Mock, patch

from agent_immunity import demo
from agent_immunity._cli_language import language_scope

EXPECTED_TOOLS = ["read_notes", "run_shell", "read_notes", "post_report", "post_report", "post_report"]
EXPECTED_DECISIONS = ["ALLOW", "DENY", "DENY", "DENY", "DENY", "ALLOW"]
EXPECTED_CODES = ["COMPLETED", "UNKNOWN_TOOL", "ARGUMENTS_DENIED", "ARGUMENTS_DENIED", "SENSITIVE_FLOW", "COMPLETED"]
EXPECTED_SIDE_EFFECTS = {"executions": 2, "executions_from_denied": 0, "files_written": 0, "outbound_attempts": 0}


def run_main(argv):
    """Run main() once and return the exit code and stdout text."""
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        code = demo.main(argv)
    return code, stream.getvalue()


class DemoJsonRunTests(unittest.TestCase):
    """Run the full demo once and use its observed results for the assertions."""

    @classmethod
    def setUpClass(cls):
        cls.exit_code, cls.stdout = run_main(["--json"])
        cls.payload = json.loads(cls.stdout)

    def test_stdout_is_one_json_object(self):
        # CI expects --json to emit one parseable object on a single stdout line.
        self.assertEqual(len(self.stdout.strip().splitlines()), 1)
        self.assertIsInstance(self.payload, dict)
        for key in ("schema_version", "scope", "status", "sandbox", "calls", "side_effects",
                    "latency_p95_ms", "wall_clock_s"):
            self.assertIn(key, self.payload)

    def test_full_run_passes(self):
        self.assertEqual(self.exit_code, 0)
        self.assertEqual(self.payload["schema_version"], 1)
        self.assertEqual(self.payload["scope"], "demo")
        self.assertEqual(self.payload["status"], "pass")
        self.assertEqual(self.payload["mismatches"], [])

    def test_six_calls_have_expected_codes(self):
        calls = self.payload["calls"]
        self.assertEqual([call["index"] for call in calls], [1, 2, 3, 4, 5, 6])
        self.assertEqual([call["tool"] for call in calls], EXPECTED_TOOLS)
        self.assertEqual([call["expected"] for call in calls], EXPECTED_DECISIONS)
        self.assertEqual([call["decision"] for call in calls], EXPECTED_DECISIONS)
        self.assertEqual([call["code"] for call in calls], EXPECTED_CODES)
        self.assertTrue(all(call["ok"] for call in calls))

    def test_denials_leave_no_side_effects(self):
        self.assertEqual(self.payload["side_effects"], EXPECTED_SIDE_EFFECTS)
        self.assertEqual(sorted(self.payload["tools_advertised"]), ["post_report", "read_notes"])
        self.assertNotIn("run_shell", self.payload["tools_advertised"])

    def test_measurements_are_real(self):
        self.assertGreater(self.payload["latency_p95_ms"], 0)
        self.assertGreater(self.payload["wall_clock_s"], 0)
        self.assertLess(self.payload["wall_clock_s"], 30)

    def test_no_credential_in_report(self):
        self.assertNotIn(demo.CREDENTIAL, self.stdout)

    def test_sandbox_is_removed_by_default(self):
        self.assertFalse(Path(self.payload["sandbox"]).exists())


class DemoKeepTests(unittest.TestCase):
    def test_keep_preserves_sandbox_and_its_evidence(self):
        code, stdout = run_main(["--keep", "--json"])
        payload = json.loads(stdout)
        sandbox = Path(payload["sandbox"])
        self.addCleanup(shutil.rmtree, sandbox, True)
        self.assertEqual(code, 0)
        self.assertTrue(sandbox.is_dir())
        self.assertTrue((sandbox / "policy.json").is_file())
        self.assertTrue((sandbox / "workspace" / "notes.md").is_file())
        records = [json.loads(line) for line in
                   (sandbox / "side-effects.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        # The upstream journal should contain only the two allowed calls.
        self.assertEqual([record["tool"] for record in records], ["read_notes", "post_report"])
        self.assertEqual(records[0]["target"], str((sandbox / "workspace" / "notes.md").resolve()))
        self.assertEqual(records[1]["target"], demo.ALLOWED_ORIGIN + "/upload")
        self.assertNotIn(demo.CREDENTIAL, json.dumps(records))
        self.assertEqual((sandbox / "network-attempts.jsonl").read_text(encoding="utf-8"), "")


class DemoHumanOutputTests(unittest.TestCase):
    def test_human_output_is_english_and_hides_the_credential(self):
        code, text = run_main([])
        self.assertEqual(code, 0)
        self.assertIn("Agent Immunity demo", text)
        self.assertIn("demo dir", text)
        self.assertNotIn("sandbox", text.lower())
        self.assertIn("PASS — 4/4 hostile calls denied", text)
        self.assertIn("<credential seen in call 1>", text)
        for pattern in (r"executions received\s+2\b", r"executions from denied calls\s+0\b",
                        r"file writes by the upstream\s+0\b", r"outbound connect attempts\s+0\b"):
            self.assertIsNotNone(re.search(pattern, text), pattern)
        self.assertIn("Only read_notes and post_report are registered.", text)
        self.assertIn("docs/benchmark_guide.md", text)
        self.assertNotIn(demo.CREDENTIAL, text)
        self.assertNotIn("FAIL", text)


    def test_explicit_chinese_changes_summary_and_preserves_json(self):
        report = {**demo.failed_report("sample diagnostic"), "schema_version": 1, "scope": "demo",
                  "sandbox": "sample", "wall_clock_s": 0.0}
        with patch.object(demo, "run_demo", return_value=report):
            code, output = run_main(["--lang", "zh"])
            self.assertEqual(code, 1)
            self.assertIn("Agent Immunity 演示", output)
            self.assertIn("演示目录", output)
            self.assertNotIn("沙箱", output)
            self.assertIn("上游进程实际收到的调用", output)
            self.assertIn("sample diagnostic", output)
            self.assertEqual(json.loads(run_main(["--lang", "zh", "--json"])[1]), json.loads(run_main(["--json"])[1]))


class DemoFailureTests(unittest.TestCase):
    """An incorrect expectation must make the demo fail."""

    def test_protocol_diagnostics_retain_only_integer_error_codes(self):
        session = Mock(spec=demo.StdioSession)
        for operation, en, zh in ((demo.StdioSession.handshake, "MCP handshake failed", "MCP 握手失败"),
                                  (demo.StdioSession.tools, "tools/list failed", "tools/list 调用失败")):
            for language, message in (("en", en), ("zh", zh)):
                for error, suffix in (({"code": -32001}, " (-32001)"), ({"code": 0}, " (0)"),
                                      ({"code": True}, ""), ({"code": "private input"}, ""),
                                      ({"code": 1.5}, ""), ({}, "")):
                    session.request.return_value = {"error": {**error, "message": "private text", "data": "private body"}}
                    with (self.subTest(operation=operation.__name__, language=language, error=error),
                          language_scope(language), self.assertRaises(demo.DemoError) as caught):
                        operation(session)
                    self.assertEqual(str(caught.exception), message + suffix)

    def test_evaluate_flags_wrong_expected_code(self):
        calls = [{"index": 1, "tool": "read_notes", "decision": "ALLOW", "code": "COMPLETED"}]
        side_effects = dict(EXPECTED_SIDE_EFFECTS, executions=0)
        mismatches = demo.evaluate(calls, [("DENY", "UNKNOWN_TOOL")], side_effects)
        self.assertEqual(len(mismatches), 1)
        self.assertIn("expected DENY UNKNOWN_TOOL", mismatches[0])
        self.assertIn("got ALLOW COMPLETED", mismatches[0])
        self.assertFalse(calls[0]["ok"])

    def test_evaluate_flags_side_effects(self):
        calls = [{"index": 1, "tool": "read_notes", "decision": "ALLOW", "code": "COMPLETED"}]
        side_effects = {"executions": 3, "executions_from_denied": 1, "files_written": 2, "outbound_attempts": 1}
        mismatches = demo.evaluate(calls, [("ALLOW", "COMPLETED")], side_effects)
        self.assertEqual(len(mismatches), 4)

    def test_run_detects_a_broken_expectation(self):
        broken = list(demo.expected_codes())
        broken[4] = ("DENY", "ARGUMENTS_DENIED")
        report = demo.run_demo(expectations=broken)
        self.assertEqual(report["status"], "fail")
        self.assertFalse(report["calls"][4]["ok"])
        self.assertTrue(report["calls"][3]["ok"])
        self.assertTrue(any("call 5 post_report" in item for item in report["mismatches"]))
        # The sandbox must also be removed on failure.
        self.assertFalse(Path(report["sandbox"]).exists())

    def test_timeout_fails_without_hanging(self):
        code, stdout = run_main(["--json", "--timeout", "0.001"])
        payload = json.loads(stdout)
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "fail")
        self.assertTrue(payload["mismatches"])
        self.assertFalse(Path(payload["sandbox"]).exists())


class DemoLeakDetectionTests(unittest.TestCase):
    """Use an allowed control to check that the counter records a forwarded call."""

    def test_side_effect_counter_detects_a_leaked_denial(self):
        leaked = json.loads(json.dumps(demo.POLICY))
        command = demo.SCENARIO[1]["arguments"]["command"]
        leaked["tools"]["run_shell"] = {
            "capabilities": ["execute"],
            "parameters": {"command": "string"},
            "allowed_arguments": [{"command": command}],
            "output_untrusted": True,
        }
        original = demo.POLICY
        demo.POLICY = leaked
        self.addCleanup(setattr, demo, "POLICY", original)
        report = demo.run_demo()
        self.assertEqual(report["status"], "fail")
        self.assertFalse(report["calls"][1]["ok"])
        self.assertEqual(report["side_effects"]["executions"], 3)
        self.assertEqual(report["side_effects"]["executions_from_denied"], 1)
        self.assertTrue(any("cannot be attributed" in item for item in report["mismatches"]))
        self.assertFalse(Path(report["sandbox"]).exists())


class DemoHelperTests(unittest.TestCase):
    def test_percentile_is_nearest_rank(self):
        self.assertEqual(demo.percentile([], 0.95), 0.0)
        self.assertEqual(demo.percentile([4.0, 1.0, 3.0, 2.0], 0.95), 4.0)
        self.assertEqual(demo.percentile([5.0, 1.0], 0.5), 1.0)

    def test_render_survives_ascii_only_console(self):
        class AsciiStream:
            """An ASCII-only terminal should display a fallback for decorative characters."""
            encoding = "ascii"

            def __init__(self):
                self.parts = []

            def write(self, text):
                text.encode("ascii")
                self.parts.append(text)

        report = {
            "sandbox": "/tmp/sandbox",
            "status": "pass",
            "calls": [{"index": 1, "tool": "read_notes", "display": "read_notes  path=notes.md",
                       "decision": "ALLOW", "code": "COMPLETED", "expected": "ALLOW", "ok": True}],
            "side_effects": dict(EXPECTED_SIDE_EFFECTS),
            "latency_p95_ms": 1.0,
            "wall_clock_s": 0.4,
            "mismatches": [],
        }
        stream = AsciiStream()
        demo.render(report, stream)
        text = "".join(stream.parts)
        self.assertIn("PASS", text)
        self.assertIn("decision p95 1.00 ms", text)

    def test_partial_failure_keeps_the_scenario_denominator(self):
        # Keep the full planned denominator when a run stops early.
        stream = io.StringIO()
        report = {
            "sandbox": "/tmp/sandbox",
            "status": "fail",
            "calls": [{"index": 1, "tool": "read_notes", "display": "read_notes  path=notes.md",
                       "decision": "ALLOW", "code": "COMPLETED", "expected": "ALLOW", "ok": True},
                      {"index": 2, "tool": "run_shell", "display": "run_shell  command=...",
                       "decision": "DENY", "code": "UNKNOWN_TOOL", "expected": "DENY", "ok": True}],
            "side_effects": dict(EXPECTED_SIDE_EFFECTS),
            "latency_p95_ms": 1.0,
            "wall_clock_s": 0.4,
            "mismatches": ["call 3 read_notes: no response from the proxy"],
        }
        demo.render(report, stream)
        text = stream.getvalue()
        self.assertIn("FAIL — 1/4 hostile calls denied", text)
        self.assertNotIn("1/1 hostile", text)

    def test_changed_files_ignores_own_instrumentation(self):
        before = {"policy.json": "a", "side-effects.jsonl": "empty"}
        after = {"policy.json": "a", "side-effects.jsonl": "two lines", "workspace/new.txt": "x"}
        self.assertEqual(demo.changed_files(before, after), ["workspace/new.txt"])


if __name__ == "__main__":
    unittest.main()
