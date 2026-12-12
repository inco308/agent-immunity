"""Distinguish a missing field, an explicit null and an unverifiable path in presence assertions."""
import json
from pathlib import Path
import unittest

from agent_immunity import drill
from tests.support import temporary_directory

FIXTURES = Path(__file__).parent / "fixtures" / "upgrade"


class FieldPresenceTests(unittest.TestCase):
    def load(self, **conditions):
        with temporary_directory() as directory:
            path = Path(directory) / "expect.json"
            spec = {"version": 1, "expect": [{"id": "convert-tokyo", **conditions}]}
            path.write_text(json.dumps(spec), encoding="utf-8")
            return drill.load_expectations(path)

    def test_exists_is_boolean_and_requires_its_own_path(self):
        for conditions in (
            {"exists": True}, {"path": "", "exists": False}, {"path": "a..b", "exists": True},
            {"path": 3, "exists": True}, {"path": "x", "exists": True, "equals": None},
            {"path": "x", "exists": "false"}, {"path": "x", "exists": 1}, {"path": "x", "exists": None},
        ):
            with self.subTest(conditions=conditions), self.assertRaisesRegex(ValueError, "exists"):
                self.load(contains="ok", **conditions)

    def check(self, value, path, expected, **extra):
        record = {"is_error": False, "json": value, **extra}
        return drill.check_expectations({"x": record}, [{"id": "x", "path": path, "exists": expected}])

    def test_object_and_array_leaf_presence_includes_null(self):
        value = {"rows": [{"name": None}, None], "empty": {}}
        for path, present in (("rows", True), ("rows.0.name", True), ("rows.0.id", False),
                              ("rows.1", True), ("rows.2", False), ("empty.name", False)):
            with self.subTest(path=path):
                self.assertEqual(self.check(value, path, present), [])
                self.assertIs(self.check(value, path, not present)[0]["actual"], present)

    def test_missing_parent_or_failed_result_cannot_prove_absence(self):
        for value, path, extra in (
            (None, "x", {}), ({}, "missing.x", {}), ({"a": 1}, "a.x", {}),
            ([], "0.x", {}), ({}, "x", {"is_error": True}), ({}, "x", {"is_error": 0}),
            ({}, "x", {"decision": "ARGUMENTS_DENIED"}),
        ):
            with self.subTest(value=value, path=path, extra=extra):
                self.assertIsNone(self.check(value, path, False, **extra)[0]["actual"])

    def test_bad_array_indices_do_not_crash_or_count_as_absence(self):
        for index in ("²", "０", "-1", "01", "x", "9" * 5000):
            with self.subTest(index=index[:5]):
                self.assertIsNone(self.check([], index, False)[0]["actual"])
                self.assertIsNone(self.check([{}], index + ".x", False)[0]["actual"])
                self.assertIs(drill._value_at([1], index), drill._MISSING)
                self.assertEqual(drill._value_at({index: 1}, index), 1)

    def test_presence_is_checked_alongside_decision_and_contains(self):
        spec = self.load(path="x", exists=True, decision="PASS", contains="ok")
        calls = {"convert-tokyo": {"is_error": False, "json": {}, "decision": "DENY", "text": "bad"}}
        self.assertEqual(len(drill.check_expectations(calls, spec["expect"])), 3)

    def test_real_observations_with_identical_catalogs_require_different_expectations(self):
        catalog = FIXTURES / "catalog-2025.9.25.json"
        for version, present in (("2025.8.4", False), ("2025.9.25", True)):
            for required in (False, True):
                with self.subTest(version=version, required=required):
                    report = drill.run(
                        FIXTURES / "policy.json", catalog, catalog,
                        new_observations=FIXTURES / f"observations-{version}.json",
                        expectations=self.load(path="source.day_of_week", exists=required),
                    )
                    self.assertEqual(report["status"], "pass" if present == required else "error")
