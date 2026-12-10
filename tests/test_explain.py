"""离线诊断码解释不能泄漏未知输入或把中断误解为回滚。"""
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
        for code, hint in (("ARGUMENTS_DENIED", "白名单"), ("UNKNOWN_TOOL", "--catalog"),
                           ("UPSTREAM_NOT_FOUND", "workspace"), ("UPSTREAM_ACCESS_DENIED", "权限"),
                           ("UPSTREAM_START_FAILED", "解释器"), ("-32002", "notifications/initialized")):
            with self.subTest(code=code):
                status, out, err = self.invoke(code)
                self.assertEqual((status, err), (0, ""))
                self.assertIn(code, out)
                self.assertIn(hint, out)

    def test_unknown_outcome_does_not_encourage_retries(self):
        for code in ("AUDIT_UNAVAILABLE", "RESULT_REJECTED", "ABORTED", "TOOL_ERROR", "UPSTREAM_ERROR",
                     "-32001", "-32003", "-32600", "-32603", "-32800"):
            with self.subTest(code=code):
                self.assertIn("勿自动重试", self.invoke(code)[1])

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
