"""Diagnostic explanations must redact unknown inputs and distinguish interruption from rollback."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest

from agent_immunity import explain


class ExplainTests(unittest.TestCase):
    def invoke(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = explain.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_known_codes(self):
        for code, hint in (("ARGUMENTS_DENIED", "allowlist"), ("UNKNOWN_TOOL", "--catalog"),
                           ("UPSTREAM_NOT_FOUND", "workspace"), ("UPSTREAM_ACCESS_DENIED", "permissions"),
                           ("UPSTREAM_START_FAILED", "interpreter"), ("-32002", "notifications/initialized")):
            with self.subTest(code=code):
                status, out, err = self.invoke(code)
                self.assertEqual((status, err), (0, ""))
                self.assertIn(code, out)
                self.assertIn(hint, out)

    def test_all_listed_codes_have_explanations_in_both_languages(self):
        default_help = self.invoke("--help")[1]
        for code in explain.HINTS:
            with self.subTest(code=code):
                self.assertIn(code, default_help.split())
                for language in ("en", "zh"):
                    status, out, err = self.invoke("--lang", language, code)
                    self.assertEqual((status, err), (0, ""))
                    self.assertTrue(out.startswith(code + " "))
                    if language == "zh":
                        self.assertIn(explain.HINTS[code], out)
                    else:
                        self.assertNotRegex(out, r"[\u4e00-\u9fff]")

    def test_unknown_outcome_does_not_encourage_retries(self):
        for code in ("AUDIT_UNAVAILABLE", "RESULT_REJECTED", "ABORTED", "TOOL_ERROR", "UPSTREAM_ERROR",
                     "-32001", "-32003", "-32600", "-32603", "-32800"):
            with self.subTest(code=code):
                self.assertIn("Do not retry automatically", self.invoke(code)[1])
                self.assertIn("勿自动重试", self.invoke("--lang", "zh", code)[1])

    def test_help_and_bad_input(self):
        status, out, err = self.invoke("--help")
        self.assertEqual((status, err), (0, ""))
        self.assertIn("AUDIT_UNAVAILABLE", out)
        marker = "private-test-input"
        for args in ((), (marker,), ("--" + marker,), ("--help", marker), ("UNKNOWN_TOOL", marker)):
            status, out, err = self.invoke(*args)
            self.assertEqual((status, out), (2, ""))
            self.assertIn("--help", err)
            self.assertNotIn(marker, err)
