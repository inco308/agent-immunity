"""Field assertions must read the channel the client actually consumes."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest

from agent_immunity import drill, probe
from agent_immunity._cli_language import language_scope
from tests.support import temporary_directory
from tests.test_drill_provenance import CATALOG, POLICY, document


class StructuredExpectationsTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def spec(self, *items, **rules):
        path = self.root / "expect.json"
        data = {"version": 1, "expect": [{"id": "convert", **item} for item in items], **rules}
        path.write_text(json.dumps(data), encoding="utf-8")
        return drill.load_expectations(path)

    def check(self, record, *items):
        return drill.check_expectations({"convert": record}, self.spec(*items)["expect"])

    def test_both_releases_can_have_the_same_wrong_structured_amount(self):
        # Seven items at 19 each. Both servers drop the quantity only in structuredContent.
        sample = document()
        sample["calls"][0].update(probe.summarize(False, ['{"total_amount":133}'], {"total_amount": 19}))
        path = self.root / "observation.json"
        path.write_text(json.dumps(sample), encoding="utf-8")
        legacy = {"path": "total_amount", "equals": 133}
        structured = {**legacy, "source": "structured"}
        for rules, status in (([legacy], "pass"), ([legacy, structured], "error")):
            with self.subTest(rules=rules):
                report = drill.run(POLICY, CATALOG, CATALOG, path, path,
                                   self.spec(*rules, ignore=["total_amount"], ignore_structured=["total_amount"]),
                                   require_evidence=True)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["changes"], [])
        failure, = report["observations"]["expectation_failures"]
        self.assertEqual((failure["call"], failure["source"], failure["path"]),
                         ("convert", "structured", "total_amount"))
        self.assertEqual((failure["expected"], failure["actual"]), ("133", "19"))
        with redirect_stdout(StringIO()) as output:
            drill.print_report(report)
        self.assertIn("structuredContent", output.getvalue())
        self.assertIn("total_amount", output.getvalue())

    def test_equal_previews_still_identify_different_json_types(self):
        record = probe.summarize(False, ['{"count":1}'], {"count": "1"})
        for source, expected, want, got, lang in (("text", "1", "string", "number", "en"),
                                                  ("structured", 1, "number", "string", "zh")):
            with self.subTest(source=source), language_scope(lang):
                failure, = self.check(record, {"source": source, "path": "count", "equals": expected})
                self.assertEqual((failure["expected"], failure["actual"]), ("1", "1"))
                self.assertEqual((failure["expected_type"], failure["actual_type"]), (want, got))
                message = f"expected {want}, got {got}" if lang == "en" else f"期望 {want}，实际 {got}"
                self.assertIn(message, failure["reason"])

    def test_channels_do_not_fall_back_to_each_other(self):
        record = probe.summarize(False, ['{"total":133,"text_only":1}'], {"total": 19, "details": {"ok": True}})
        self.assertEqual(self.check(record,
            {"path": "total", "equals": 133}, {"source": "text", "path": "total", "equals": 133},
            {"source": "structured", "path": "total", "equals": 19},
            {"source": "structured", "path": "text_only", "exists": False},
            {"source": "text", "path": "details", "exists": False}), [])
        failures = self.check(record, {"path": "total", "equals": 19},
                              {"source": "structured", "path": "text_only", "equals": 1},
                              {"source": "text", "path": "details.ok", "equals": True})
        self.assertEqual([f["source"] for f in failures], ["text", "structured", "text"])

    def test_structured_fields_can_accompany_plain_text_and_a_decision(self):
        record = {**probe.summarize(False, ["Report ready"], {"total": 133}), "decision": "PASS"}
        item = {"source": "structured", "path": "total", "equals": 133, "contains": "ready", "decision": "PASS"}
        self.assertEqual(self.check(record, item), [])
        failures = self.check(record, {**item, "contains": "133", "decision": "DENY"})
        self.assertEqual(len(failures), 2)
        self.assertEqual(self.check({**record, "text": ""}, {**item, "contains": "total"})[0]["expected"], "total")

    def test_structured_nested_fields_keep_null_boolean_and_number_semantics(self):
        record = {"is_error": False, "structured": {"lines": [{"amount": None, "ok": True, "units": 3}]}}
        for path, rule in (("lines.0.amount", {"exists": True}), ("lines.0.amount", {"equals": None}),
                           ("lines.0.units", {"equals": 3.0}), ("lines.0.other", {"exists": False}),
                           ("lines.1", {"exists": False})):
            with self.subTest(path=path, rule=rule):
                self.assertEqual(self.check(record, {"source": "structured", "path": path, **rule}), [])
        for path, rule in (("lines.0.ok", {"equals": 1}), ("lines", {"equals": [{"amount": None, "ok": 1, "units": 3}]}),
                           ("lines.0.missing", {"equals": None}), ("lines.0.amount", {"exists": False}),
                           ("lines.7.id", {"exists": False}), ("lines.0.amount.id", {"exists": False}),
                           ("lines.01", {"exists": False}), ("lines.０", {"exists": False})):
            with self.subTest(path=path, rule=rule):
                failure, = self.check(record, {"source": "structured", "path": path, **rule})
                self.assertEqual((failure["source"], failure["path"]), ("structured", path))

    def test_missing_invalid_or_failed_result_cannot_prove_a_value_or_absence(self):
        base = {"is_error": False, "json": {"total": 133}}
        records = [base, *[{**base, "structured": value} for value in (None, False, [], [{"total": 133}], "bad")],
                   {"structured": {"total": 133}},
                   *[{**base, "structured": {"total": 133}, **extra}
                     for extra in ({"is_error": True}, {"is_error": 0}, {"decision": "DENY"}, {"decision": None})]]
        for record in records:
            with self.subTest(record=record):
                failures = self.check(record, {"source": "structured", "path": "total", "equals": 133},
                                      {"source": "structured", "path": "missing", "exists": False})
                self.assertEqual([failure["source"] for failure in failures], ["structured", "structured"])
        item = {"source": "structured", "path": "missing", "exists": False}
        self.assertEqual(self.check({**base, "structured": {}}, item), [])
        missing, = drill.check_expectations({}, self.spec(item)["expect"])
        self.assertEqual((missing["source"], missing["path"]), ("structured", "missing"))

    def test_python_callers_cannot_skip_a_value_check_by_combining_operators(self):
        calls = {"convert": probe.summarize(False, ['{"total":19}'], {"total": 19})}
        for source in ({}, {"source": "text"}, {"source": "structured"}):
            for rule in ({"path": "total", "exists": True, "equals": 133},
                         {"path": "total", "exists": None}, {"equals": 133}):
                with self.subTest(source=source, rule=rule):
                    with self.assertRaises(ValueError):
                        self.spec({**source, **rule})
                    with self.assertRaises(ValueError):
                        drill.check_expectations(calls, [{"id": "convert", **source, **rule}])

    def test_invalid_source_is_never_silently_treated_as_text(self):
        for invalid in ("", "Structured", "structuredContent", "json", "both", None, 1, False, [], {}):
            item = {"source": invalid, "path": "total", "equals": 133}
            with self.subTest(source=invalid):
                with self.assertRaisesRegex(ValueError, "source"):
                    self.spec(item)
                with self.assertRaisesRegex(ValueError, "source"):
                    drill.check_expectations({"convert": {"json": {"total": 133}}}, [{"id": "convert", **item}])
        for rule in ({"decision": "PASS"}, {"contains": "ready"}, {"path": "", "equals": 1},
                     {"path": "lines..id", "equals": 1}):
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, "source|path"):
                self.spec({"source": "structured", **rule})
