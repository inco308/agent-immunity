"""Keep both original-policy checks and report permission differences when comparing a candidate policy."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import doctor, drill
from tests.support import temporary_directory


class CandidateDrillTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.policy = self.write_policy("original.json", [])
        self.candidate = self.write_policy("candidate.json", ["locale"])
        self.old = self.write_catalog("old.json", [])
        self.new = self.write_catalog("new.json", ["locale"])

    def write_policy(self, name, required):
        path = self.root / name
        tool = {"capabilities": ["compute"], "parameters": {"locale": "string"}, "required": required}
        path.write_text(json.dumps({"version": 1, "workspace": ".", "tools": {"format_time": tool}}), encoding="utf-8")
        return path

    def write_catalog(self, name, required):
        path = self.root / name
        schema = {"type": "object", "properties": {"locale": {"type": "string"}}, "required": required}
        tool = {"name": "format_time", "inputSchema": schema}
        path.write_text(json.dumps({"tools": [tool]}), encoding="utf-8")
        return path

    def test_repair_retains_original_incompatibility_for_review(self):
        # The newly required field was already optional. Making it required only narrows the candidate policy.
        original = drill.run(self.policy, self.old, self.new)
        self.assertNotIn("candidate", original)
        self.assertEqual(original["status"], "error")
        report = drill.run(self.policy, self.old, self.new, candidate_policy=self.candidate)
        for key in ("baseline", "upgraded", "changes"):
            self.assertEqual(report[key], original[key])
        self.assertEqual(report["baseline"]["status"], "pass")
        self.assertEqual(report["upgraded"]["status"], "error")
        self.assertEqual(report["candidate"], doctor.check(self.candidate, self.new, baseline_path=self.policy))
        self.assertEqual(report["candidate"]["status"], "pass")
        self.assertEqual(report["status"], "review")

    def test_local_tightening_alone_changes_client_contract(self):
        report = drill.run(self.policy, self.old, self.old, candidate_policy=self.candidate)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["policy_changes"], [
            {"kind": "REQUIRED_STRICTENED", "tool": "format_time", "field": "locale"}])

    def test_bad_candidate_points_to_correct_option(self):
        report = drill.run(self.policy, self.old, self.new, candidate_policy=self.root / "absent.json")
        self.assertIsNone(report["policy_changes"])
        self.assertEqual(report["status"], "error")
        self.assertIn("--candidate-policy", report["candidate"]["findings"][0]["message"])

    def test_inputs_cannot_be_replaced_by_output(self):
        for source in (self.policy, self.candidate, self.old, self.new):
            before = source.read_bytes()
            with self.subTest(source=source), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                drill.main(["--policy", str(self.policy), "--candidate-policy", str(self.candidate),
                            "--old-catalog", str(self.old), "--new-catalog", str(self.new),
                            "--output", str(source)])
            self.assertEqual(error.exception.code, 1)
            self.assertEqual(source.read_bytes(), before)

    def test_output_alias_cannot_overwrite_candidate(self):
        alias = self.root / "report.json"
        try:
            alias.hardlink_to(self.candidate)
        except OSError:
            self.skipTest("当前目录不支持硬链接")
        before = self.candidate.read_bytes()
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            drill.main(["--policy", str(self.policy), "--candidate-policy", str(self.candidate),
                        "--old-catalog", str(self.old), "--new-catalog", str(self.new), "--output", str(alias)])
        self.assertEqual(self.candidate.read_bytes(), before)

    def test_load_each_catalog_once(self):
        folder = self.root / "nested"
        folder.mkdir()
        with patch.object(doctor, "read_catalog", wraps=doctor.read_catalog) as load, \
                patch.object(doctor.Policy, "load", wraps=doctor.Policy.load) as load_policy:
            drill.run(folder / ".." / self.policy.name, self.old, self.new, candidate_policy=self.candidate)
        self.assertEqual(load.call_count, 2)
        self.assertEqual(load_policy.call_count, 2)

    def test_incompatible_candidate_still_blocks(self):
        report = drill.run(self.policy, self.old, self.new, candidate_policy=self.policy)
        self.assertEqual(report["status"], "error")
        self.assertIn("REQUIRED_MISMATCH", [f["code"] for f in report["candidate"]["findings"]])

    def test_wider_policy_without_catalog_drift_needs_review(self):
        report = drill.run(self.candidate, self.old, self.old, candidate_policy=self.policy)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["upgraded"]["status"], "pass")
        self.assertEqual(report["status"], "review")
        self.assertIn("POLICY_REQUIRED_REDUCED", [f["code"] for f in report["candidate"]["findings"]])

    def test_explicit_chinese_json_matches_library_default(self):
        output = StringIO()
        with redirect_stdout(output):
            status = drill.main(["--lang", "zh", "--policy", str(self.policy), "--old-catalog", str(self.old),
                                 "--new-catalog", str(self.new), "--candidate-policy", str(self.candidate), "--json"])
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(output.getvalue()),
                         drill.run(self.policy, self.old, self.new, candidate_policy=self.candidate))
