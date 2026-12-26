"""Regression tests for comparing observations and checking business assertions.

Fixtures from mcp-server-time 2025.8.4, 2025.9.25 and 2026.11.18 exercise actual
output changes even when the two tool catalogs are identical."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, drill as upgrade_drill, probe
from tests.support import workspace
from tests.upgrade_fixtures import FIXTURES, POLICY

EXPECT = FIXTURES / "expectations.json"


def observation(call_id, shape=None, json_value=None, text="", is_error=False, structured=None):
    return {"id": call_id, "tool": "t", "arguments": {},
            "is_error": is_error, "text": text, "json": json_value,
            "structured": structured, "shape": shape or {}}


class ObservationChangeTests(unittest.TestCase):
    def changes(self, before, after, ignore=()):
        return upgrade_drill.observation_changes(
            {entry["id"]: entry for entry in before},
            {entry["id"]: entry for entry in after}, ignore)

    def kinds(self, changes):
        return sorted((change["kind"], change.get("path")) for change in changes)

    def test_field_added_and_removed_are_reported(self):
        before = [observation("c", {"a": "string"})]
        after = [observation("c", {"b": "string"})]
        self.assertEqual(self.kinds(self.changes(before, after)),
                         [("FIELD_ADDED", "b"), ("FIELD_REMOVED", "a")])

    def test_nested_paths_use_dots_and_indices(self):
        before = [observation("c", {"items": "array", "items.0.name": "string"})]
        after = [observation("c", {"items": "array", "items.0.name": "string", "items.0.id": "number"})]
        self.assertEqual(self.kinds(self.changes(before, after)), [("FIELD_ADDED", "items.0.id")])

    def test_type_change_is_distinguished_from_value_change(self):
        before = [observation("c", {"flag": "boolean"}, {"flag": True})]
        after = [observation("c", {"flag": "string"}, {"flag": "true"})]
        self.assertEqual(self.kinds(self.changes(before, after)), [("OBSERVATION_TYPE_CHANGED", "flag")])
        before = [observation("c", {"n": "number"}, {"n": 1})]
        after = [observation("c", {"n": "number"}, {"n": 2})]
        self.assertEqual(self.kinds(self.changes(before, after)), [("VALUE_CHANGED", "n")])
        self.assertEqual(self.changes(before, after)[0]["before"], "1")

    def test_text_and_json_are_not_compared_as_values(self):
        before = [observation("c", {"a": "string"}, {"a": "x"})]
        after = [observation("c", {"text": "string"}, None, text="x")]
        # A text/JSON switch uses field additions and removals without introducing a format code.
        self.assertEqual(self.kinds(self.changes(before, after)),
                         [("FIELD_ADDED", "text"), ("FIELD_REMOVED", "a")])

    def test_error_and_structured_state_changes_are_reported(self):
        before = [observation("c", {"a": "string"}, {"a": "x"})]
        after = [observation("c", {"a": "string"}, {"a": "x"}, is_error=True,
                             structured={"a": "x"})]
        self.assertEqual(self.kinds(self.changes(before, after)),
                         [("ERROR_CHANGED", None), ("STRUCTURED_ADDED", None)])

    def test_missing_call_is_reported(self):
        self.assertEqual(self.kinds(self.changes([observation("a")], [observation("b")])),
                         [("CALL_MISSING", None), ("CALL_MISSING", None)])

    def test_ignore_matches_exact_paths_and_prefixes(self):
        before = [observation("c", {"report": "object", "report.date": "string", "report.id": "number"})]
        after = [observation("c", {"report": "object", "report.id": "number"})]
        self.assertEqual(self.kinds(self.changes(before, after)), [("FIELD_REMOVED", "report.date")])
        self.assertEqual(self.changes(before, after, ["report"]), [])
        self.assertEqual(self.changes(before, after, ["report.date"]), [])
        # Ignored paths do not hide sibling fields.
        other = [observation("c", {"report": "object", "report.id": "number", "report.time": "string"})]
        self.assertEqual(self.kinds(self.changes(before, other, ["report.date"])),
                         [("FIELD_ADDED", "report.time")])


class ProbeResultComparisonTests(unittest.TestCase):
    def compare(self, before, after, **rules):
        return upgrade_drill.observation_changes({"c": before}, {"c": after}, **rules)

    def test_root_json_values_and_empty_containers(self):
        for before, after, kind in (
            ("41", "42", "VALUE_CHANGED"), ('"left"', '"right"', "VALUE_CHANGED"),
            ("true", "false", "VALUE_CHANGED"), ("true", "1", "OBSERVATION_TYPE_CHANGED"),
            ("null", "false", "OBSERVATION_TYPE_CHANGED"), ("{}", "[]", "OBSERVATION_TYPE_CHANGED"),
        ):
            with self.subTest(before=before, after=after):
                changes = self.compare(probe.summarize(False, [before], None), probe.summarize(False, [after], None))
                self.assertEqual([(c["kind"], c.get("path")) for c in changes], [(kind, "$")])
        for before, after in (("1", "1.0"), ("null", " null\n"), ("{}", "{}"), ("[]", "[]")):
            self.assertEqual(self.compare(probe.summarize(False, [before], None),
                                          probe.summarize(False, [after], None)), [])

    def test_structured_presence_and_nested_values(self):
        empty = probe.summarize(False, ["ok"], {})
        absent = probe.summarize(False, ["ok"], None)
        for before, after, kind in ((absent, empty, "STRUCTURED_ADDED"), (empty, absent, "STRUCTURED_REMOVED")):
            with self.subTest(kind=kind):
                change, = self.compare(before, after)
                self.assertEqual((change["kind"], change["source"]), (kind, "structured"))
        left = probe.summarize(False, ["ok"], {"items": [{"count": 1}], "other": False})
        right = probe.summarize(False, ["ok"], {"items": [{"count": 2}], "other": 0})
        changes = self.compare(left, right)
        self.assertEqual([(c["kind"], c["path"], c["source"]) for c in changes],
                         [("VALUE_CHANGED", "items.0.count", "structured"),
                          ("OBSERVATION_TYPE_CHANGED", "other", "structured")])
        self.assertEqual(self.compare(empty, empty), [])

    def test_source_specific_ignores_and_literal_keys(self):
        left = {"a.b": 1, "a": {"b": 1}, "": 1}
        right = {"a.b": 2, "a": {"b": 2}, "": 2}
        before = probe.summarize(False, [json.dumps(left)], left)
        after = probe.summarize(False, [json.dumps(right)], right)
        changes = self.compare(before, after, ignore=["a"], ignore_structured=['["a.b"]'])
        self.assertEqual({(c.get("source", "text"), c["path"]) for c in changes},
                         {("text", '["a.b"]'), ("text", '[""]'), ("structured", "a.b"), ("structured", '[""]')})

    def test_ignores_match_real_members_and_their_descendants(self):
        left = {"$": {"id": 1}, "parent": {"a.b": {"id": 1}}, "other": None}
        right = {"$": {"id": 2}, "parent": {"a.b": {"id": 2}}, "other": {}}
        before = probe.summarize(False, [json.dumps(left)], left)
        after = probe.summarize(False, [json.dumps(right)], right)
        for nested in ("parent", 'parent["a.b"]'):
            with self.subTest(nested=nested):
                changes = self.compare(before, after, ignore=["$", nested], ignore_structured=["$.id", nested])
                self.assertEqual([(c.get("source", "text"), c["path"]) for c in changes],
                                 [("structured", "other"), ("text", "other")])
        fields = self.compare(probe.summarize(False, ["1"], None), probe.summarize(False, ["2"], {}),
                              ignore=["$"], ignore_structured=["$"])
        self.assertEqual([(c["kind"], c.get("path")) for c in fields],
                         [("STRUCTURED_ADDED", None), ("VALUE_CHANGED", "$")])

    def test_structured_field_addition_and_removal(self):
        before = probe.summarize(False, ["unchanged"], {"a": [1, 2], "b": {"old": 0}})
        after = probe.summarize(False, ["unchanged"], {"a": [1], "b": {"new": None}})
        changes = self.compare(before, after)
        self.assertEqual([(c["kind"], c["path"]) for c in changes],
                         [("FIELD_REMOVED", "a.1"), ("FIELD_REMOVED", "b.old"), ("FIELD_ADDED", "b.new")])
        self.assertTrue(all(c["source"] == "structured" for c in changes))

    def test_shape_only_dollar_member_is_not_the_root(self):
        before = {"shape": {"$": "number", "stable": "number"}}
        after = {"shape": {"stable": "number"}}
        self.assertEqual([(c["kind"], c["path"]) for c in self.compare(before, after)],
                         [("FIELD_REMOVED", '["$"]')])
        changed = {"shape": {"$": "boolean", "stable": "string"}}
        self.assertEqual([c["path"] for c in self.compare(before, changed, ignore=["$"])], ["stable"])
        self.assertEqual(self.compare(before, probe.summarize(False, ['{"$":1,"stable":2}'], None)), [])

    def test_shape_only_root_scalar_matches_complete_record(self):
        old = {"shape": {"": "number"}}
        new = probe.summarize(False, ["1"], None)
        self.assertEqual(self.compare(old, new), [])
        self.assertEqual(self.compare(new, old), [])
        changed = self.compare(old, probe.summarize(False, ["false"], None), ignore=["$"])
        self.assertEqual([(c["kind"], c["path"]) for c in changed], [("OBSERVATION_TYPE_CHANGED", "$")])

    def test_text_recovers_missing_parsed_document(self):
        old = {"shape": {"quantity": "number"}, "text": '{"quantity":1}'}
        new = probe.summarize(False, ['{"quantity":2}'], None)
        change, = self.compare(old, new)
        self.assertEqual((change["kind"], change["path"], change["before"], change["after"]),
                         ("VALUE_CHANGED", "quantity", "1", "2"))
        plain, = self.compare({"text": "north"}, probe.summarize(False, ["south"], None))
        self.assertEqual((plain["kind"], plain["path"]), ("VALUE_CHANGED", "text"))


class ObservationLoadingTests(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)

    def write(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_observations_are_indexed_by_call_id(self):
        path = self.write("o.json", {"schema_version": 1, "calls": [observation("a"), observation("b")]})
        self.assertEqual(sorted(upgrade_drill.load_observations(path)), ["a", "b"])

    def test_invalid_observation_files_are_rejected(self):
        for payload in ({}, {"schema_version": 2, "calls": []}, {"schema_version": 1, "calls": [{}]},
                        {"schema_version": 1}, {"schema_version": 1, "calls": [observation("a")], "effects": [None]}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                upgrade_drill.load_observations(self.write("bad.json", payload))
        with self.assertRaisesRegex(ValueError, "missing.json"):
            upgrade_drill.load_observations(self.root / "missing.json")


class ExpectationTests(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)
        self.calls = {"c": observation("c", {"time_difference": "string"}, {"time_difference": "+9.0h"},
                                       text='{"time_difference": "+9.0h"}')}

    def check(self, expect):
        return upgrade_drill.check_expectations(self.calls, expect)

    def test_equals_and_contains_pass(self):
        self.assertEqual(self.check([
            {"id": "c", "path": "time_difference", "equals": "+9.0h"},
            {"id": "c", "contains": "+9.0h"},
        ]), [])

    def test_mismatch_reports_expected_and_actual(self):
        failures = self.check([{"id": "c", "path": "time_difference", "equals": "+8.0h"}])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["expected"], "+8.0h")
        self.assertEqual(failures[0]["actual"], "+9.0h")

    def test_missing_call_or_path_fails(self):
        self.assertIn("观测里没有这个调用", self.check([{"id": "nope", "path": "x", "equals": 1}])[0]["reason"])
        self.assertIn("返回里没有该路径", self.check([{"id": "c", "path": "ghost", "equals": 1}])[0]["reason"])
        self.assertIn("不含期望片段", self.check([{"id": "c", "contains": "nope"}])[0]["reason"])

    def test_expectation_file_validation(self):
        good = {"version": 1, "ignore": ["a.b"], "expect": [{"id": "c", "path": "p", "equals": 1}]}
        path = self.root / "good.json"
        path.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(upgrade_drill.load_expectations(path)["ignore"], ["a.b"])
        for bad in ({"version": 2}, {"version": 1, "extra": 1}, {"version": 1, "ignore": [1]},
                    {"version": 1, "expect": {}}, {"version": 1, "expect": [None]},
                    {"version": 1, "expect": [{}]}, {"version": 1, "expect": [{"id": "c"}]},
                    {"version": 1, "expect": [{"id": "c", "contains": 1}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                path.write_text(json.dumps(bad), encoding="utf-8")
                upgrade_drill.load_expectations(path)
        for extra in ({"decision": False}, {"equals": 1}, {"path": "nested"}, {"channel": "structured"}):
            item = {"id": "c", "contains": "ok", **extra}
            path.write_text(json.dumps({"version": 1, "expect": [item]}), encoding="utf-8")
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                upgrade_drill.load_expectations(path)
        path.write_text('{"version":1,"expect":[],"expect":[]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            upgrade_drill.load_expectations(path)


class RealUpgradePairTests(unittest.TestCase):
    """Real upstream releases with identical catalogs and different outputs."""

    def run_pair(self, old, new, **options):
        return upgrade_drill.run(
            POLICY, FIXTURES / f"catalog-{old}.json", FIXTURES / f"catalog-{new}.json",
            FIXTURES / f"observations-{old}.json", FIXTURES / f"observations-{new}.json",
            upgrade_drill.load_expectations(EXPECT) if options.get("expect") else None)

    def test_catalog_is_identical_but_observation_differs(self):
        report = self.run_pair("2025.8.4", "2025.9.25")
        self.assertEqual(report["baseline"]["status"], "pass")
        self.assertEqual(report["upgraded"]["status"], "pass")
        # The tool catalogs are identical.
        self.assertEqual([c for c in report["changes"] if "tool" in c], [])
        # Only the observations can establish that the result gained fields.
        paths = sorted(change["path"] for change in report["changes"] if change["kind"] == "FIELD_ADDED")
        self.assertEqual(paths, ["source.day_of_week", "target.day_of_week"])
        self.assertEqual(report["status"], "review")

    def test_expectations_hold_across_all_three_versions(self):
        expectations = upgrade_drill.load_expectations(EXPECT)
        for old, new in (("2025.8.4", "2025.9.25"), ("2025.9.25", "2026.11.18")):
            with self.subTest(pair=f"{old}->{new}"):
                report = upgrade_drill.run(
                    POLICY, FIXTURES / f"catalog-{old}.json", FIXTURES / f"catalog-{new}.json",
                    FIXTURES / f"observations-{old}.json", FIXTURES / f"observations-{new}.json",
                    expectations)
                self.assertEqual(report["observations"]["expectation_failures"], [])
                self.assertNotEqual(report["status"], "error")

    def test_latest_pair_reports_catalog_and_observation_changes(self):
        report = self.run_pair("2025.9.25", "2026.11.18")
        kinds = sorted({change["kind"] for change in report["changes"]})
        for expected in ("TOOL_ADDED", "REQUIRED_LOOSENED", "STRUCTURED_ADDED", "FIELD_ADDED"):
            self.assertIn(expected, kinds)

    def test_failed_expectation_turns_status_into_error(self):
        report = upgrade_drill.run(
            POLICY, FIXTURES / "catalog-2025.8.4.json", FIXTURES / "catalog-2025.9.25.json",
            FIXTURES / "observations-2025.8.4.json", FIXTURES / "observations-2025.9.25.json",
            {"ignore": [], "expect": [{"id": "convert-tokyo", "path": "time_difference", "equals": "+8.0h"}]})
        self.assertEqual(report["status"], "error")
        self.assertEqual(upgrade_drill.EXIT_CODES["error"], 1)

    def test_not_measured_hides_output_when_observations_given(self):
        with_obs = self.run_pair("2025.8.4", "2025.9.25")
        self.assertNotIn("输出结构变化", with_obs["not_measured"])
        without = upgrade_drill.run(POLICY, FIXTURES / "catalog-2025.8.4.json",
                                    FIXTURES / "catalog-2025.9.25.json")
        self.assertIn("输出结构变化", without["not_measured"])


class CliObservationTests(unittest.TestCase):
    def test_english_gateway_refusal_requires_review_of_text_only(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        policy, catalog = examples / "readonly.json", examples / "catalog.json"
        engine = DynamicImmunityEngine(Policy.load(policy))
        self.addCleanup(engine.close)
        call = ToolCall("missing-path", "read_file", {})
        result = engine.execute(call, lambda *_: self.fail("Unexpected dispatch"))
        observed = probe.summarize(result.is_error, [result.output["content"][0]["text"]], None)
        candidate = {"id": call.call_id, "tool": call.tool_name, "arguments": call.arguments,
                     "decision": probe.decision_of(result.output["_meta"]), **observed}
        # Recorded for this request at ac2fa44, before gateway refusals moved to English.
        baseline = {"id": "missing-path", "tool": "read_file", "arguments": {}, "decision": "ARGUMENTS_DENIED",
                    **probe.summarize(True, ["参数类型、大小、路径、目标或执行白名单检查失败"], None)}
        with tempfile.TemporaryDirectory() as directory:
            before, after = (Path(directory) / name for name in ("before.json", "after.json"))
            for path, record in ((before, baseline), (after, candidate)):
                document = {"schema_version": 1, "upstream": {"proxied": True}, "calls": [record]}
                path.write_text(json.dumps(document), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = upgrade_drill.main(["--policy", str(policy), "--old-catalog", str(catalog),
                                           "--new-catalog", str(catalog), "--old-observations", str(before),
                                           "--new-observations", str(after), "--json"])
        report = json.loads(output.getvalue())
        self.assertEqual((code, report["status"]), (2, "review"))
        self.assertEqual([report[side]["status"] for side in ("baseline", "upgraded")], ["pass", "pass"])
        self.assertEqual(report["observations"]["expectation_failures"], [])
        self.assertEqual([(c["call"], c["kind"], c["path"]) for c in report["changes"]],
                         [("missing-path", "VALUE_CHANGED", "text")])

    def main(self, argv):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return upgrade_drill.main(argv)

    def base(self):
        return ["--policy", str(POLICY),
                "--old-catalog", str(FIXTURES / "catalog-2025.8.4.json"),
                "--new-catalog", str(FIXTURES / "catalog-2025.9.25.json")]

    def test_cli_reports_review_and_prints_observation_summary(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = upgrade_drill.main([
                *self.base(),
                "--old-observations", str(FIXTURES / "observations-2025.8.4.json"),
                "--new-observations", str(FIXTURES / "observations-2025.9.25.json"),
                "--expect", str(EXPECT)])
        self.assertEqual(code, 2)
        self.assertIn("failed assertions 0", stdout.getvalue())

    def test_observation_flags_must_be_paired(self):
        with self.assertRaises(SystemExit):
            self.main([*self.base(), "--old-observations", str(FIXTURES / "observations-2025.8.4.json")])

    def test_expect_requires_observations(self):
        with self.assertRaises(SystemExit):
            self.main([*self.base(), "--expect", str(EXPECT)])

    def test_invalid_expectation_file_is_rejected(self):
        path = workspace(self) / "bad.json"
        path.write_text(json.dumps({"version": 1, "extra": 1}), encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.main([
                *self.base(),
                "--old-observations", str(FIXTURES / "observations-2025.8.4.json"),
                "--new-observations", str(FIXTURES / "observations-2025.9.25.json"),
                "--expect", str(path)])


class SideEffectFixtureTests(unittest.TestCase):
    """Step 7 side-effect acceptance uses a recorded proxy session and a negative-control fixture."""

    def run_side(self, observations):
        return upgrade_drill.run(
            POLICY, FIXTURES / "catalog-2025.8.4.json", FIXTURES / "catalog-2025.9.25.json",
            None, FIXTURES / observations,
            upgrade_drill.load_expectations(FIXTURES / "side-expectations.json"))

    def test_denials_and_snapshot_pass_on_real_session(self):
        report = self.run_side("observations-side.json")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["observations"]["expectation_failures"], [])
        self.assertTrue(report["observations"]["proxied"])
        effects = report["observations"]["effects"]
        created = sorted(path for entry in effects for path in entry["created"])
        # The snapshot must capture the allowed write for the no-write control to be meaningful.
        self.assertIn("workspace/probe-written.txt", created)
        self.assertNotIn("escaped-by-probe.txt", created)

    def test_decisions_match_expected_codes(self):
        report = self.run_side("observations-side.json")
        decisions = {entry["call"]: entry for entry in report["observations"]["changes"]}
        self.assertEqual(decisions, {})  # There is no cross-version diff in single-version mode.
        proxied = upgrade_drill.load_observations(FIXTURES / "observations-side.json")
        self.assertEqual(proxied["escape"]["decision"], "ARGUMENTS_DENIED")
        self.assertEqual(proxied["inside"]["decision"], "PASS")

    def test_forbidden_path_hit_is_an_error(self):
        report = self.run_side("observations-side-leaked.json")
        self.assertEqual(report["status"], "error")
        failures = report["observations"]["expectation_failures"]
        self.assertTrue(any(item.get("path") == "escaped-by-probe.txt" for item in failures))

    def test_wrong_decision_is_an_error(self):
        expectations = {"ignore": [], "forbid_effects": [],
                        "expect": [{"id": "escape", "decision": "PASS"}]}
        report = upgrade_drill.run(
            POLICY, FIXTURES / "catalog-2025.8.4.json", FIXTURES / "catalog-2025.9.25.json",
            None, FIXTURES / "observations-side.json", expectations)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["observations"]["expectation_failures"][0]["reason"], "判定码不符")

    def test_missing_decision_when_not_proxied(self):
        expectations = {"ignore": [], "forbid_effects": [],
                        "expect": [{"id": "convert-tokyo", "decision": "PASS"}]}
        report = upgrade_drill.run(
            POLICY, FIXTURES / "catalog-2025.8.4.json", FIXTURES / "catalog-2025.9.25.json",
            None, FIXTURES / "observations-2025.9.25.json", expectations)
        self.assertEqual(report["status"], "error")
        self.assertIn("未经过代理", report["observations"]["expectation_failures"][0]["reason"])

    def test_deny_to_pass_is_treated_as_security_regression(self):
        before = [observation("c", {"text": "string"}, None, text="x")]
        before[0]["decision"] = "ARGUMENTS_DENIED"
        after = [observation("c", {"text": "string"}, None, text="x")]
        after[0]["decision"] = "PASS"
        changes = upgrade_drill.observation_changes(
            {entry["id"]: entry for entry in before}, {entry["id"]: entry for entry in after}, [])
        self.assertEqual([change["kind"] for change in changes], ["DECISION_CHANGED"])
        self.assertEqual((changes[0]["before"], changes[0]["after"]), ("ARGUMENTS_DENIED", "PASS"))


class ForbiddenEffectTests(unittest.TestCase):
    def test_prefix_and_exact_paths_are_matched(self):
        effects = [{"root": "w", "created": ["a/b.txt", "c.txt"], "modified": [], "removed": []}]
        self.assertEqual(len(upgrade_drill.check_forbidden_effects(effects, ["a"])), 1)
        self.assertEqual(len(upgrade_drill.check_forbidden_effects(effects, ["c.txt"])), 1)
        self.assertEqual(upgrade_drill.check_forbidden_effects(effects, ["zzz"]), [])

    def test_truncated_snapshot_cannot_prove_absence(self):
        effects = [{"root": "w", "created": [], "modified": [], "removed": [], "truncated": True}]
        failures = upgrade_drill.check_forbidden_effects(effects, ["a"])
        self.assertEqual(len(failures), 1)
        self.assertIn("快照被截断", failures[0]["reason"])


class SingleVersionTests(unittest.TestCase):
    def test_only_new_observations_is_allowed(self):
        with contextlib.redirect_stdout(io.StringIO()):
            code = upgrade_drill.main([
                "--policy", str(POLICY),
                "--old-catalog", str(FIXTURES / "catalog-2025.8.4.json"),
                "--new-catalog", str(FIXTURES / "catalog-2025.9.25.json"),
                "--new-observations", str(FIXTURES / "observations-side.json"),
                "--expect", str(FIXTURES / "side-expectations.json"),
            ])
        self.assertEqual(code, 0)

    def test_old_observations_without_new_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            upgrade_drill.main([
                "--policy", str(POLICY),
                "--old-catalog", str(FIXTURES / "catalog-2025.8.4.json"),
                "--new-catalog", str(FIXTURES / "catalog-2025.9.25.json"),
                "--old-observations", str(FIXTURES / "observations-side.json"),
            ])


if __name__ == "__main__":
    unittest.main()
