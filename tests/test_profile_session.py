"""Exercise small tracking and scoring-failure cases. The full stress workload requires --stress."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from scripts import profile_session as runner
from tests.support import temporary_directory


class SessionProfileTests(unittest.TestCase):
    def invoke(self, *args):
        output = io.StringIO()
        with temporary_directory() as root, patch.object(runner, "SIZES", (2,)), redirect_stdout(output):
            target = Path(root) / "session.json"
            status = runner.main(["--output", str(target), "--repeats", "1", *args])
            report = target.read_text(encoding="utf-8")
            self.assertEqual(json.loads(report), json.loads(output.getvalue()))
            self.assertNotIn(runner._secret(0), report + output.getvalue())
        return status, json.loads(report)

    def test_default_skips_stress_and_checks_one_sample(self):
        with patch.object(runner, "_stress") as stress:
            code, report = self.invoke()
        stress.assert_not_called()
        self.assertEqual(code, 0)
        self.assertNotIn("stress", report)
        row, = report["results"]
        self.assertTrue(row["passed"])
        self.assertEqual(set(row["timings"]), {"public", "first_base64", "last_hex"})
        for sample in row["timings"].values():
            self.assertEqual(sample["median_us"], sample["p95_us"])

    def test_stress_repeats_independently_and_mismatch_fails(self):
        calls = []

        def probe():
            calls.append(runner.tracemalloc.is_tracing())
            return {"hit": len(calls) == 1}

        with patch.object(runner, "STRESS_CASES", {"probe": probe, "ok": lambda: {"hit": True}}):
            code, report = self.invoke("--stress")
        self.assertEqual(calls, [False, True])
        self.assertEqual(code, 1)
        bad, good = report["stress"]["results"]
        self.assertFalse(bad["repeat_consistent"])
        self.assertFalse(bad["passed"])
        self.assertTrue(good["passed"])
        self.assertIn("peak_bytes", good)
        self.assertIn("elapsed_us", good)

    def test_false_checks_and_exceptions_never_score_or_expose_input(self):
        error = ValueError(runner._secret(0))
        cases = {"failed": lambda: {"hit": False}, "empty": lambda: {},
                 "first_error": Mock(side_effect=error),
                 "memory_error": Mock(side_effect=[{"hit": True}, error])}
        with patch.object(runner, "STRESS_CASES", cases), patch.object(runner, "profile", side_effect=error):
            code, report = self.invoke("--stress")
        self.assertFalse(runner.tracemalloc.is_tracing())
        self.assertEqual(code, 1)
        self.assertFalse(report["results"][0]["passed"])
        rows = report["stress"]["results"]
        self.assertEqual([row["case"] for row in rows], list(cases))
        self.assertFalse(any(row["passed"] for row in rows))
        self.assertNotIn("elapsed_us", rows[2])
        self.assertNotIn("peak_bytes", rows[3])

    def test_limit_kind_and_unexpected_success_are_distinct(self):
        self.assertTrue(runner._rejects(runner.TrackingLimit, Mock(side_effect=runner.TrackingLimit)))
        self.assertFalse(runner._rejects(runner.TrackingLimit, Mock(side_effect=runner.UnverifiedPayload)))
        self.assertFalse(runner._rejects(runner.UnverifiedPayload, Mock(side_effect=runner.TrackingLimit)))
        self.assertFalse(runner._rejects(runner.TrackingLimit, lambda: True))

    def test_clear_failure_and_invalid_repeats(self):
        with patch.object(runner.TaintTracker, "clear", return_value=None):
            code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertFalse(report["results"][0]["passed"])
        for count in ("0", "10001"):
            with self.subTest(count=count), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                runner.main(["--repeats", count])
