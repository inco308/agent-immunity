"""Check top-level parameter enum changes, value comparisons and the report's scope."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from agent_immunity import drill

FIXTURES = Path(__file__).parent / "fixtures" / "upgrade"


def catalog(**prop):
    return {"sample": {"type": "object", "properties": {"unit": prop}}}


class EnumDriftTests(unittest.TestCase):
    def test_direction_counts_and_privacy(self):
        unrestricted = catalog(type="string")
        narrow = catalog(type="string", enum=["private-a"])
        wide = catalog(type="string", enum=["private-a", "private-b"])
        changed = catalog(type="string", enum=["private-b", "private-c"])
        clean = {"findings": []}
        for old, new, kind, before, after in (
            (unrestricted, narrow, "ENUM_ADDED", None, 1),
            (wide, unrestricted, "ENUM_REMOVED", 2, None),
            (wide, narrow, "ENUM_NARROWED", 2, 1),
            (narrow, wide, "ENUM_WIDENED", 1, 2),
            (wide, changed, "ENUM_REPLACED", 2, 2),
            (narrow, changed, "ENUM_REPLACED", 1, 2),
        ):
            with self.subTest(kind=kind):
                changes = drill.catalog_drift(old, new)
                change, = changes
                self.assertEqual((change["kind"], change["tool"], change["field"]), (kind, "sample", "unit"))
                self.assertEqual((change["before_count"], change["after_count"]), (before, after))
                self.assertTrue(change["message"])
                self.assertNotIn("private-", str(changes))
                self.assertEqual(drill.verdict(clean, clean, changes), "review")

    def test_json_equality_ignores_enum_and_object_order_but_preserves_array_order(self):
        old = catalog(enum=[{"x": [1, None], "y": True}, 0, False, "0", [], {}])
        new = catalog(enum=[{}, [], "0", False, -0.0, {"y": True, "x": [1.0, None]}])
        self.assertEqual(drill.catalog_drift(old, new), [])
        for left, right in (([1, None], [None, 1]), (True, 1), (False, 0), ({"x": [0]}, {"x": [False]}),
                            ("1", 1), ([], {}), (1.25, 1.5)):
            with self.subTest(left=left):
                change, = drill.catalog_drift(catalog(enum=[left]), catalog(enum=[right]))
                self.assertEqual(change["kind"], "ENUM_REPLACED")

    def test_type_and_enum_can_change_together(self):
        changes = drill.catalog_drift(catalog(type="integer", enum=[1]), catalog(type="string", enum=["1"]))
        self.assertEqual([c["kind"] for c in changes], ["TYPE_CHANGED", "ENUM_REPLACED"])

    def test_invalid_enums_including_single_sided_tools(self):
        for values in (None, True, "private-value", [], {}, [1, 1.0], [{"x": 0}, {"x": -0.0}],
                       ["private-value", "private-value"], [float("inf")], [[float("nan")]]):
            bad = catalog(enum=values)
            for old, new in ((bad, {}), ({}, bad), (bad, bad)):
                with self.subTest(values=values), self.assertRaisesRegex(ValueError, "enum") as raised:
                    drill.catalog_drift(old, new)
                self.assertNotIn("private-value", str(raised.exception))

    def test_cli_reports_enum_on_hidden_and_visible_tools(self):
        for name, field, doctor_status in (("get_current_time", "timezone", "pass"),
                                           ("convert_time", "source_timezone", "review")):
            with self.subTest(name=name):
                self.check_cli(name, field, doctor_status)

    def check_cli(self, name, field, doctor_status):
        with tempfile.TemporaryDirectory() as directory:
            data = json.loads((FIXTURES / "catalog-2025.9.25.json").read_text(encoding="utf8"))
            tool = next(t for t in data["tools"] if t["name"] == name)
            paths = [Path(directory) / name for name in ("old.json", "new.json")]
            for path, values in zip(paths, (["private-a", "private-b"], ["private-b"]), strict=True):
                tool["inputSchema"]["properties"][field]["enum"] = values
                path.write_text(json.dumps(data), encoding="utf8")
            argv = ["--policy", str(FIXTURES / "policy.json"), "--old-catalog", str(paths[0]),
                    "--new-catalog", str(paths[1])]
            for options in ([], ["--json"]):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(drill.main(argv + options), 2)
                self.assertNotIn("private-", output.getvalue())
                self.assertIn("ENUM_NARROWED", output.getvalue())
                if options:
                    report = json.loads(output.getvalue())
                    for side in ("baseline", "upgraded"):
                        self.assertEqual(report[side]["status"], doctor_status)
                    self.assertEqual(report["changes"][0]["field"], field)
