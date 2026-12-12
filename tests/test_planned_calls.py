"""Check the planned calls and successful outcomes on both sides of the one-command upgrade."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import drill
from tests.support import temporary_directory
from tests.test_drill_provenance import CATALOG, POLICY, document


class PlannedCallTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.old, self.new = root / "old.json", root / "new.json"
        self.docs = [document(), document()]
        self.plan = [{"id": "convert", "tool": "convert_time", "arguments": {"a": 1.0}}]

    def evaluate(self, *, decision=None, forbid=(), planned=True):
        for data, path in zip(self.docs, (self.old, self.new), strict=True):
            path.write_text(json.dumps(data), encoding="utf-8")
        checks = [] if decision is None else [{"id": "convert", "decision": decision}]
        return drill.run(POLICY, CATALOG, CATALOG, self.old, self.new,
                         {"ignore": [], "expect": checks, "forbid_effects": list(forbid)},
                         require_evidence=True, planned_calls=self.plan if planned else None)

    def test_default_arguments_and_single_read(self):
        del self.plan[0]["arguments"]
        for doc in self.docs:
            doc["calls"][0]["arguments"] = {}
        with patch.object(drill, "load_observation_document", wraps=drill.load_observation_document) as read:
            report = self.evaluate()
        self.assertEqual(read.call_count, 2)
        self.assertEqual(report["status"], "pass")
        with redirect_stdout(StringIO()) as output:
            drill.print_report(report, as_json=True)
        self.assertEqual(json.loads(output.getvalue()), report)
        with redirect_stdout(StringIO()) as output:
            drill.print_report(report)
        self.assertIn("PASS", output.getvalue())

    def test_missing_side_is_not_a_comparison(self):
        with self.assertRaises(ValueError):
            drill.run(POLICY, CATALOG, CATALOG, new_observations=self.new, planned_calls=self.plan)

    def test_both_wrong_in_the_same_way(self):
        self.assertEqual(self.evaluate()["status"], "pass")
        for change in ({"id": "another"}, {"tool": "different"}, {"arguments": {"a": True}}):
            with self.subTest(change=change):
                self.docs = [document(), document()]
                for doc in self.docs:
                    doc["calls"][0].update(change)
                self.assertEqual(self.evaluate()["status"], "error")
        self.plan.append({"id": "last", "tool": "convert_time"})
        for doc in self.docs:
            doc["calls"].insert(0, {**doc["calls"][0], "id": "last", "arguments": {}})
        self.assertEqual(self.evaluate()["status"], "error")

    def test_matching_upstream_errors_are_not_successful(self):
        for doc in self.docs:
            doc["calls"][0]["is_error"] = True
        self.assertEqual(self.evaluate(planned=False)["status"], "pass")
        for decision in (None, "PASS"):
            report = self.evaluate(decision=decision)
            self.assertEqual(report["status"], "error")
            failures = report["observations"]["expectation_failures"]
            self.assertEqual([item["reason"][:3] for item in failures], ["旧观测", "新观测"])

    def test_denial_must_be_explicit_and_consistent(self):
        self.docs[1]["calls"][0].update(decision="UNKNOWN_TOOL", is_error=True)
        self.assertEqual(self.evaluate(decision="UNKNOWN_TOOL")["status"], "review")
        self.docs[0]["calls"][0].update(decision="UNKNOWN_TOOL", is_error=True)
        self.assertEqual(self.evaluate(decision="UNKNOWN_TOOL")["status"], "pass")
        self.assertEqual(self.evaluate()["status"], "error")
        self.assertEqual(self.evaluate(decision="ARGUMENTS_DENIED")["status"], "error")
        self.docs[0]["calls"][0]["is_error"] = False
        self.assertEqual(self.evaluate(decision="UNKNOWN_TOOL")["status"], "error")

    def test_both_snapshots_must_be_complete_but_forbidden_paths_apply_to_new_only(self):
        snapshot = {"root": "w", "truncated": False, "created": [], "modified": [], "removed": []}
        self.docs[0]["effects"] = [{**snapshot, "created": ["x"]}]
        self.docs[1]["effects"] = [snapshot.copy()]
        self.assertEqual(self.evaluate(forbid=["x"])["status"], "pass")
        for doc in self.docs:
            for change in ({"truncated": True}, {"incomplete": {"before": "io_error"}}):
                original = doc["effects"]
                doc["effects"] = [{**snapshot, **change}]
                self.assertEqual(self.evaluate()["status"], "error")
                doc["effects"] = original
