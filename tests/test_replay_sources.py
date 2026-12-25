"""历史对照只解析与原始记录摘要一致的源码。"""
import hashlib
import unittest
from unittest.mock import patch

from evals import compare_ollama_recovery as recovery


class ReplaySourceTests(unittest.TestCase):
    def setUp(self):
        self.code = b"def prepare(): pass\nasync def connected(): pass\n"
        self.report = {"backend": {"provenance": {
            "source_base_commit": "1" * 40,
            "runtime_file_sha256": {recovery.RUNNER: hashlib.sha256(self.code).hexdigest()},
        }}}

    def test_snapshot_commit_can_supply_the_exact_recorded_code(self):
        responses = [b"old", "2" * 40, self.code.replace(b"\n", b"\r\n")]
        with patch.object(recovery.subprocess, "check_output", side_effect=responses) as git:
            result = recovery._policy_setup(self.report, recovery.BEFORE)
        self.assertEqual(set(result), {"prepare", "connected"})
        self.assertIn("2" * 40 + ":" + recovery.RUNNER, git.call_args.args[0])

    def test_snapshot_does_not_override_the_digest(self):
        responses = [b"old", "2" * 40, self.code + b"# changed"]
        with (patch.object(recovery.subprocess, "check_output", side_effect=responses),
              self.assertRaises(recovery.ComparisonError)):
            recovery._policy_setup(self.report, recovery.BEFORE)

    def test_external_report_cannot_select_another_snapshot(self):
        with (patch.object(recovery.subprocess, "check_output", return_value=b"old") as git,
              self.assertRaises(recovery.ComparisonError)):
            recovery._policy_setup(self.report, recovery.REPO.parent / "outside.json")
        git.assert_called_once()
