"""Check observation completeness, policy binding and effects on both sides of an upgrade."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import Policy, drill, evidence
from tests.support import temporary_directory, workspace
from tests.upgrade_fixtures import CANDIDATE, CATALOG, FIXTURES, POLICY, UPGRADED, document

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
        record = json.loads(OBSERVATIONS.read_bytes())
        record["effects"] = []
        with temporary_directory() as directory:
            path = Path(directory) / "empty.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            report = self.evaluate(path, forbidden=["escaped-by-probe.txt"])
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["observations"]["expectation_failures"][0]["reason"])

    def test_call_id_cannot_be_empty_or_mask_a_conflicting_decision(self):
        with temporary_directory() as directory:
            path = Path(directory) / "calls.json"
            for call_id in ("", "escape"):
                with self.subTest(call_id=call_id):
                    record = json.loads(OBSERVATIONS.read_bytes())
                    original = next(call for call in record["calls"] if call["id"] == "escape")
                    record["calls"].insert(0, {**original, "id": call_id, "decision": "PASS"})
                    path.write_text(json.dumps(record), encoding="utf-8")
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
            self.assertIn("expected boolean, got number", output.getvalue())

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
        record = json.loads(OBSERVATIONS.read_bytes())
        del record["effects"][0]["truncated"]
        with temporary_directory() as directory:
            path = Path(directory) / "incomplete.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "truncated"):
                self.evaluate(path, forbidden=["a.txt"])


class DrillProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)

    def write(self, data, side="new"):
        path = self.root / f"{side}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def evaluate(self, data, **kwargs):
        return drill.run(POLICY, CATALOG, CATALOG, new_observations=self.write(data), **kwargs)

    def test_language_changes_diagnostics_but_preserves_observed_values(self):
        paths = []
        for side, value in (("old", "样本  甲"), ("new", "样本  乙")):
            data = document()
            data["evidence"]["server_name"] = "上游工具"
            data["calls"][0]["structured"] = {"状态": value}
            paths.append(self.write(data, side))
        options = ["--policy", str(POLICY), "--old-catalog", str(CATALOG), "--new-catalog", str(CATALOG),
                   "--old-observations", str(paths[0]), "--new-observations", str(paths[1]), "--require-evidence", "--json"]
        for prefix, message in (([], "The value at this result path changed."),
                                (["--lang", "zh"], "同一字段的取值发生变化。")):
            with self.subTest(prefix=prefix), redirect_stdout(StringIO()) as output:
                self.assertEqual(drill.main([*prefix, *options]), 2)
                report = json.loads(output.getvalue())
            change, = report["changes"]
            self.assertEqual(change["message"], message)
            self.assertEqual((change["kind"], change["source"], change["path"], change["before"], change["after"]),
                             ("VALUE_CHANGED", "structured", "状态", "样本  甲", "样本  乙"))
            for binding in report["observations"]["evidence"].values():
                self.assertEqual((binding["status"], binding["server_name"]), ("matched", "上游工具"))

    def test_strict_cli_checks_matching_proxy_and_legacy_document(self):
        data = document()
        for bound, code, status in ((True, 0, "matched"), (False, 1, "missing")):
            if not bound:
                del data["evidence"]
                self.assertEqual(self.evaluate(data)["status"], "pass")
            with self.subTest(bound=bound), redirect_stdout(StringIO()) as output:
                actual = drill.main(["--policy", str(POLICY), "--old-catalog", str(CATALOG),
                                     "--new-catalog", str(CATALOG), "--new-observations", str(self.write(data)),
                                     "--require-evidence", "--json"])
                self.assertEqual(actual, code)
                report = json.loads(output.getvalue())
                self.assertEqual(report["observations"]["evidence"]["new"]["status"], status)

    def test_no_observation_is_not_a_strict_pass(self):
        with self.assertRaises(ValueError):
            drill.run(POLICY, CATALOG, CATALOG, require_evidence=True)

    def test_strict_candidate_checks_both_sides_and_preserves_review(self):
        old, new = document(), document(CANDIDATE, UPGRADED)
        for previous, current, status in (
            (old, new, "review"), (old, old, "error"), (new, new, "error"),
            ({key: value for key, value in old.items() if key != "evidence"}, new, "error"),
            (document(None), new, "error"),
        ):
            with self.subTest(status=status):
                report = drill.run(POLICY, CATALOG, UPGRADED, self.write(previous, "old"), self.write(current),
                                   candidate_policy=CANDIDATE, require_evidence=True)
                self.assertEqual(report["status"], status)
                if status == "review":
                    for side in ("old", "new"):
                        self.assertEqual(report["observations"]["evidence"][side]["status"], "matched")

    def test_declared_evidence_mismatches_fail_even_without_strict_mode(self):
        for key in ("catalog_sha256", "policy_sha256"):
            with self.subTest(key=key):
                data = document()
                data["evidence"][key] = "0" * 64
                report = self.evaluate(data)
                self.assertEqual(report["status"], "error")
                self.assertEqual(report["observations"]["evidence"]["new"]["status"], "mismatch")

    def test_malformed_evidence_cannot_fall_back_to_legacy(self):
        for section, field, value in (
            ("upstream", "proxied", 1), ("upstream", "proxied", "false"),
            ("evidence", "version", True), ("evidence", "version", 2),
            ("evidence", "server_name", " "), ("evidence", "server_version", None),
            ("evidence", "protocol_version", "other"), ("evidence", "protocol_version", []), ("evidence", "agent_immunity", ""),
            ("evidence", "catalog_sha256", "xyz"), ("evidence", "policy_sha256", None),
        ):
            with self.subTest(field=field, value=value):
                data = document()
                data[section][field] = value
                self.assertEqual(self.evaluate(data)["status"], "error")
        self.assertEqual(self.evaluate({**document(), "evidence": None})["status"], "error")

    def test_direct_must_match_full_catalog_including_hidden_tools(self):
        data = document(None)
        del data["calls"][0]["decision"]
        data["evidence"]["catalog_sha256"] = document()["evidence"]["catalog_sha256"]
        report = self.evaluate(data)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["observations"]["evidence"]["new"]["status"], "mismatch")

    def test_direct_catalog_cannot_validate_policy_or_decisions(self):
        data = document(None)
        del data["calls"][0]["decision"]
        self.assertEqual(self.evaluate(data)["status"], "pass")
        self.assertEqual(self.evaluate(data, require_evidence=True)["status"], "error")
        data["calls"][0]["decision"] = "PASS"
        expectations = {"ignore": [], "expect": [{"id": "convert", "decision": "PASS"}]}
        self.assertEqual(self.evaluate(data, expectations=expectations)["status"], "error")
        data["evidence"]["policy_sha256"] = evidence.policy_digest(Policy.load(POLICY))
        self.assertEqual(self.evaluate(data)["status"], "error")

    def test_calls_require_complete_evidence(self):
        for key in ("decision", "arguments", "tool", "shape", "is_error", "text", "json", "structured"):
            with self.subTest(key=key):
                data = document()
                del data["calls"][0][key]
                self.assertEqual(self.evaluate(data, require_evidence=True)["status"], "error")
        data = document()
        data["calls"][0]["shape"] = 1
        with self.assertRaisesRegex(ValueError, "shape"):
            self.evaluate(data, require_evidence=True)

    def test_same_id_requires_same_tool_arguments_and_order(self):
        old = document()
        old["calls"].append({**old["calls"][0], "id": "next"})
        for change, status in (({"tool": "other"}, "error"), ({"arguments": {"a": True}}, "error"),
                               ({"arguments": {"a": 1.0}}, "pass"), (None, "error")):
            with self.subTest(change=change):
                new = document()
                new["calls"].append(old["calls"][1])
                if change is None:
                    new["calls"].reverse()
                else:
                    new["calls"][0].update(change)
                report = self.evaluate(new, old_observations=self.write(old, "old"), require_evidence=True)
                self.assertEqual(report["status"], status)
