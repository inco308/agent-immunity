"""Evaluate assertions against one complete observation; missing evidence cannot establish a pass."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import drill
from tests.support import temporary_directory

FIXTURES = Path(__file__).parent / "fixtures" / "upgrade"
POLICY = FIXTURES / "policy.json"
CATALOG = FIXTURES / "catalog-2025.9.25.json"
OBSERVATIONS = FIXTURES / "observations-side.json"


class DrillEvidenceTests(unittest.TestCase):
    def evaluate(self, path, *, forbidden=()):
        return drill.run(POLICY, CATALOG, CATALOG, new_observations=path,
                         expectations={"ignore": [], "expect": [], "forbid_effects": list(forbidden)})

    def test_no_snapshot_can_only_pass_without_effect_assertions(self):
        path = FIXTURES / "observations-2025.9.25.json"
        self.assertEqual(self.evaluate(path)["status"], "pass")
        report = self.evaluate(path, forbidden=["escaped-by-probe.txt"])
        self.assertEqual(report["status"], "error")
        self.assertTrue(any(item.get("reason") for item in report["observations"]["expectation_failures"]))

    def test_explicit_empty_snapshot_list_cannot_prove_absence(self):
        document = json.loads(OBSERVATIONS.read_bytes())
        document["effects"] = []
        with temporary_directory() as directory:
            path = Path(directory) / "empty.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            report = self.evaluate(path, forbidden=["escaped-by-probe.txt"])
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["observations"]["expectation_failures"][0]["reason"])

    def test_call_id_cannot_be_empty_or_mask_a_conflicting_decision(self):
        with temporary_directory() as directory:
            path = Path(directory) / "calls.json"
            for call_id in ("", "escape"):
                with self.subTest(call_id=call_id):
                    document = json.loads(OBSERVATIONS.read_bytes())
                    original = next(call for call in document["calls"] if call["id"] == "escape")
                    document["calls"].insert(0, {**original, "id": call_id, "decision": "PASS"})
                    path.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self.evaluate(path)

    def test_calls_and_effects_share_one_document_read(self):
        with patch.object(drill, "load_observation_document", wraps=drill.load_observation_document) as read:
            report = self.evaluate(OBSERVATIONS, forbidden=["escaped-by-probe.txt"])
        read.assert_called_once_with(OBSERVATIONS)
        self.assertEqual(report["status"], "pass")
        self.assertIn("escape", report["observations"]["calls"])
        self.assertTrue(report["observations"]["effects"])

    def test_all_conditions_for_same_call_must_hold(self):
        calls = {"x": {"text": "ok", "decision": "PASS", "json": {"nested": [1]}}}
        item = {"id": "x", "contains": "ok", "decision": "SENSITIVE_FLOW", "path": "nested", "equals": [True]}
        failures = drill.check_expectations(calls, [item])
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(f["reason"] for f in failures))
        item.update(decision="PASS", equals=[1.0])
        self.assertEqual(drill.check_expectations(calls, [item]), [])

    def test_extra_conditions_are_validated(self):
        with temporary_directory() as directory:
            path = Path(directory) / "assertions.json"
            for extra in ({"decision": False}, {"equals": 1}, {"path": "nested"}):
                item = {"id": "x", "contains": "ok", **extra}
                path.write_text(json.dumps({"version": 1, "expect": [item]}), encoding="utf-8")
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    drill.load_expectations(path)
            path.write_text('{"version":1,"expect":[],"expect":[]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                drill.load_expectations(path)

    def test_mismatch_in_text_report_exits_one_without_traceback(self):
        with temporary_directory() as directory:
            root = Path(directory)
            obs = {"schema_version": 1, "calls": [{"id": "x", "json": {"done": 1}}]}
            spec = {"version": 1, "expect": [{"id": "x", "path": "done", "equals": True}]}
            for name, data in (("obs.json", obs), ("spec.json", spec)):
                (root / name).write_text(json.dumps(data), encoding="utf-8")
            with redirect_stdout(StringIO()) as output:
                status = drill.main(["--old-catalog", str(CATALOG), "--new-catalog", str(CATALOG),
                                     "--policy", str(POLICY), "--new-observations", str(root / "obs.json"),
                                     "--expect", str(root / "spec.json")])
            self.assertEqual(status, 1)
            self.assertIn("Result differs from the expected value", output.getvalue())

    def test_incomplete_effects_and_windows_paths(self):
        effects = {"root": "w", "created": [r"private\data.txt"], "removed": [], "modified": [], "truncated": False}
        for entry in ({}, {**effects, "modified": "oops"}, effects):
            with self.subTest(entry=entry):
                self.assertTrue(drill.check_forbidden_effects([entry], ["private"]))

    def test_effect_paths_are_relative_to_watched_root(self):
        effects = [{"root": "w", "created": ["a/b.txt"], "modified": [], "removed": [], "truncated": False}]
        for name in ("./a//b.txt", "./a/", r"a\b.txt"):
            with self.subTest(name=name):
                self.assertEqual(drill.check_forbidden_effects(effects, [name])[0]["path"], "a/b.txt")
        for name in ("..", "a/../b", ".", "/a", "C:/a"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                drill.check_forbidden_effects(effects, [name])

    def test_cannot_ignore_expectations_without_observations(self):
        with self.assertRaises(ValueError):
            drill.run(POLICY, CATALOG, CATALOG, expectations={"forbid_effects": ["a"]})

    def test_observation_needs_explicit_snapshot_completeness(self):
        document = json.loads(OBSERVATIONS.read_bytes())
        del document["effects"][0]["truncated"]
        with temporary_directory() as directory:
            path = Path(directory) / "incomplete.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "truncated"):
                self.evaluate(path, forbidden=["a.txt"])
