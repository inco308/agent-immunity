"""Regression tests for upgrade drift reports.

The 2025.9.25 and 2026.11.18 catalogs are tools/list snapshots from the corresponding
mcp-server-time PyPI releases using MCP SDKs 1.30.0 and 2.3.0. They retain name and
inputSchema. The synthetic catalogs exercise error paths and do not represent releases.
Both real catalogs pass doctor individually; comparing them reveals changes that
individual compatibility checks cannot detect."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_immunity import drill as upgrade_drill

FIXTURES = Path(__file__).parent / "fixtures" / "upgrade"
POLICY = FIXTURES / "policy.json"


def fixture(name):
    return FIXTURES / name


class CatalogDriftTests(unittest.TestCase):
    def drift(self, before, after):
        return upgrade_drill.catalog_drift(
            upgrade_drill.doctor.read_catalog(fixture(before)),
            upgrade_drill.doctor.read_catalog(fixture(after)))

    def test_real_version_pair_reports_added_tool_and_loosened_required(self):
        changes = self.drift("catalog-2025.9.25.json", "catalog-2026.11.18.json")
        kinds = sorted((change["kind"], change["tool"], change.get("field")) for change in changes)
        self.assertEqual(kinds, [
            ("REQUIRED_LOOSENED", "convert_time", "source_timezone"),
            ("REQUIRED_LOOSENED", "convert_time", "target_timezone"),
            ("REQUIRED_LOOSENED", "get_current_time", "timezone"),
            ("TOOL_ADDED", "get_time_ago", None),
        ])
        for change in changes:
            self.assertIn("message", change)

    def test_identical_catalog_has_no_drift(self):
        self.assertEqual(self.drift("catalog-2025.9.25.json", "catalog-2025.9.25.json"), [])

    def test_tool_removal_and_strictened_required_are_reported(self):
        removed = self.drift("catalog-2025.9.25.json", "catalog-synthetic-tool-removed.json")
        self.assertEqual([(c["kind"], c["tool"]) for c in removed], [("TOOL_REMOVED", "convert_time")])
        strictened = self.drift("catalog-2025.9.25.json", "catalog-synthetic-strictened.json")
        self.assertIn(("REQUIRED_STRICTENED", "convert_time", "locale"),
                      [(c["kind"], c["tool"], c.get("field")) for c in strictened])


class DrillReportTests(unittest.TestCase):
    def run_drill(self, before, after):
        return upgrade_drill.run(POLICY, fixture(before), fixture(after))

    def test_real_drift_is_review_even_though_doctor_passes_both(self):
        report = self.run_drill("catalog-2025.9.25.json", "catalog-2026.11.18.json")
        # Both individual catalogs pass doctor; comparing them still reveals a change.
        self.assertEqual(report["baseline"]["status"], "pass")
        self.assertEqual(report["upgraded"]["status"], "pass")
        self.assertEqual(report["status"], "review")
        self.assertEqual(upgrade_drill.EXIT_CODES[report["status"]], 2)
        self.assertEqual(report["upgraded"]["hidden_tools"], 2)
        self.assertEqual(report["baseline"]["hidden_tools"], 1)

    def test_same_catalog_passes(self):
        report = self.run_drill("catalog-2025.9.25.json", "catalog-2025.9.25.json")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(upgrade_drill.EXIT_CODES[report["status"]], 0)

    def test_upstream_strictening_is_an_error(self):
        report = self.run_drill("catalog-2025.9.25.json", "catalog-synthetic-strictened.json")
        self.assertEqual(report["status"], "error")
        self.assertEqual(upgrade_drill.EXIT_CODES[report["status"]], 1)
        self.assertIn("REQUIRED_MISMATCH",
                      [finding["code"] for finding in report["upgraded"]["findings"]])

    def test_upstream_tool_removal_is_an_error(self):
        report = self.run_drill("catalog-2025.9.25.json", "catalog-synthetic-tool-removed.json")
        self.assertEqual(report["status"], "error")
        self.assertIn("TOOL_MISSING",
                      [finding["code"] for finding in report["upgraded"]["findings"]])

    def test_report_declares_what_it_does_not_measure(self):
        report = self.run_drill("catalog-2025.9.25.json", "catalog-2026.11.18.json")
        self.assertEqual(report["scope"], "UPGRADE_DRIFT")
        self.assertIn("输出结构变化", report["not_measured"])
        # Without --watch snapshots, the report must list file side effects as unmeasured.
        self.assertTrue(any("副作用是否发生" in item for item in report["not_measured"]))


class CliTests(unittest.TestCase):
    def main(self, argv):
        # Capture argparse diagnostics and report output so tests keep their standard streams quiet.
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return upgrade_drill.main(argv)

    def test_cli_exit_code_matches_status(self):
        self.assertEqual(self.main([
            "--policy", str(POLICY),
            "--old-catalog", str(fixture("catalog-2025.9.25.json")),
            "--new-catalog", str(fixture("catalog-2026.11.18.json")),
            "--json",
        ]), 2)

    def test_cli_writes_report_file(self):
        # Use addCleanup because Python 3.10 lacks TestCase.enterContext.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name) / "report.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = upgrade_drill.main([
                "--policy", str(POLICY),
                "--old-catalog", str(fixture("catalog-2025.9.25.json")),
                "--new-catalog", str(fixture("catalog-2026.11.18.json")),
                "--output", str(target),
            ])
        self.assertEqual(code, 2)
        report = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(report["scope"], "UPGRADE_DRIFT")
        self.assertEqual(len(report["changes"]), 4)

    def test_missing_catalog_file_is_a_clean_error_not_a_traceback(self):
        # Missing input produces no current report. An old report must not be mistaken for this run's result.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name) / "report.json"
        target.write_bytes(b'{"status": "pass"}')
        stderr = io.StringIO()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as caught:
            upgrade_drill.main([
                "--policy", str(POLICY),
                "--old-catalog", str(fixture("does-not-exist.json")),
                "--new-catalog", str(fixture("catalog-2026.11.18.json")),
                "--json", "--output", str(target),
            ])
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("Cannot read catalog snapshot", stderr.getvalue())
        self.assertIn("No report was written", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(target.read_bytes(), b'{"status": "pass"}')

    def test_failed_report_replace_preserves_previous_report(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            target.write_bytes(b"previous")
            args = ["--policy", str(POLICY), "--old-catalog", str(fixture("catalog-2025.9.25.json")),
                    "--new-catalog", str(fixture("catalog-2025.9.25.json")), "--output", str(target)]
            with patch("agent_immunity.capture.os.replace", side_effect=PermissionError), self.assertRaises(SystemExit) as caught:
                self.main(args)
            self.assertEqual(caught.exception.code, 1)
            self.assertEqual(target.read_bytes(), b"previous")
            self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_error_verdict_writes_a_current_report(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            target.write_bytes(b"previous")
            self.assertEqual(self.main(["--policy", str(POLICY), "--old-catalog", str(fixture("catalog-2025.9.25.json")),
                                        "--new-catalog", str(fixture("catalog-synthetic-strictened.json")),
                                        "--output", str(target)]), 1)
            self.assertEqual(json.loads(target.read_bytes())["status"], "error")

    def test_closed_stdout_fails_after_current_report_is_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            read_fd, write_fd = os.pipe()
            os.close(read_fd)
            with os.fdopen(write_fd, "wb") as sink:
                result = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", "-m", "agent_immunity.drill",
                     "--policy", str(POLICY), "--old-catalog", str(fixture("catalog-2025.9.25.json")),
                     "--new-catalog", str(fixture("catalog-2026.11.18.json")), "--output", str(target), "--json"],
                    stdout=sink, stderr=subprocess.PIPE, timeout=15, check=False,
                )
            self.assertEqual(result.returncode, 1)
            self.assertIn("The report was written", result.stderr.decode("utf-8"))
            self.assertEqual(json.loads(target.read_bytes())["status"], "review")

    def test_catalogs_are_required(self):
        with self.assertRaises(SystemExit) as caught:
            self.main(["--policy", str(POLICY),
                       "--old-catalog", str(fixture("catalog-2025.9.25.json"))])
        self.assertEqual(caught.exception.code, 1)
        with self.assertRaises(SystemExit) as help_exit:
            self.main(["--help"])
        self.assertEqual(help_exit.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
