"""Stub only upstream collection and exercise actual CLI dispatch, preflight checks and strict observation comparison."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from agent_immunity import capture, cli, drill, probe
from tests.support import temporary_directory
from tests.test_drill_provenance import CATALOG, FIXTURES, POLICY, UPGRADED, document


class UpgradeCliTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "验收 结果"
        self.calls = FIXTURES / "calls.json"
        self.candidate = self.root / "独立 工作区" / "候选策略.json"
        self.candidate.parent.mkdir()
        self.candidate.write_bytes(POLICY.read_bytes())
        self.commands = {
            "old": [sys.executable, "-I", "old script.py", "--zone", "UTC"],
            "new": [sys.executable, "-B", "new script.py", "--zone", "UTC"],
        }
        self.steps = []
        self.probe_options = []
        self.fail_at = None
        self.new_catalog = CATALOG
        self.drop_evidence = False
        self.snapshot_overrides = {}
        self.structured_results = {}
        self.after_old_probe = None
        self.new_version = "2025.9.25"

    def collect(self, kind, args):
        side = ("old", "new")[len(self.steps) % 2]
        self.steps.append((kind, side))
        args = list(map(str, args))
        separator = args.index("--")
        self.assertEqual(args[separator + 1:], self.commands[side])
        options = args[:separator]
        path = Path(options[options.index("--output") + 1])
        self.assertEqual(path, self.output / f"{side}-{kind}.json")
        policy = self.candidate if side == "new" and self.candidate else POLICY
        if len(self.steps) == self.fail_at:
            return 2
        if kind == "catalog":
            self.assertEqual(Path(options[options.index("--cwd") + 1]), policy.parent.resolve())
            path.write_bytes((self.new_catalog if side == "new" else CATALOG).read_bytes())
        else:
            self.probe_options.append(options)
            self.assertIn("--record-evidence", options)
            self.assertEqual(Path(options[options.index("--policy") + 1]).resolve(), policy.resolve())
            self.assertNotIn("--cwd", options)
            self.assertEqual(probe.load_calls(options[options.index("--calls") + 1]), probe.load_calls(self.calls))
            data = document(policy, self.output / f"{side}-catalog.json")
            version = self.new_version if side == "new" else "2025.8.4"
            fixture = json.loads((FIXTURES / f"observations-{version}.json").read_bytes())
            data["calls"] = [dict(fixture["calls"][0], decision="PASS")]
            if side in self.structured_results:
                data["calls"][0]["structured"] = self.structured_results[side]
            if "--watch" in options:
                data["effects"] = [{"root": options[options.index("--watch") + 1], "mode": "sha256",
                                    "created": [], "modified": [], "removed": [], "truncated": False,
                                    **self.snapshot_overrides.get(side, {})}]
            if self.drop_evidence and side == "new":
                del data["evidence"]
            path.write_text(json.dumps(data), encoding="utf-8")
            if side == "old" and self.after_old_probe:
                self.after_old_probe()
        return 0

    def invoke(self, *options, stdout=None, lang=None):
        prefix = ["--lang", lang] if lang else []
        args = [*prefix, "upgrade", "--policy", str(POLICY), "--calls", str(self.calls),
                "--output-dir", str(self.output), *options]
        if self.candidate:
            args.extend(["--candidate-policy", str(self.candidate)])
        args.extend(["--old", *self.commands["old"], "--new", *self.commands["new"]])
        with (
            patch.object(capture, "main", side_effect=lambda argv: self.collect("catalog", argv)),
            patch.object(probe, "main", side_effect=lambda argv: self.collect("observations", argv)),
            redirect_stdout(stdout if stdout is not None else StringIO()), redirect_stderr(StringIO()),
        ):
            return cli.main(args)

    def test_two_catalogs_before_probes_then_real_strict_drill(self):
        self.assertEqual(self.invoke("--expect", str(FIXTURES / "expectations.json")), 2)
        self.assertEqual(self.steps, [("catalog", "old"), ("catalog", "new"),
                                      ("observations", "old"), ("observations", "new")])
        report = json.loads((self.output / "report.json").read_bytes())
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["candidate"]["status"], "pass")
        self.assertEqual([item["path"] for item in report["changes"]],
                         ["source.day_of_week", "target.day_of_week"])
        for side in ("old", "new"):
            self.assertEqual(report["observations"]["evidence"][side]["status"], "matched")

    def test_no_candidate_reuses_original_policy_for_both(self):
        self.candidate = None
        self.new_version = "2025.8.4"
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(len(self.steps), 4)

    def test_does_not_silently_accept_missing_evidence(self):
        self.drop_evidence = True
        self.assertEqual(self.invoke(), 1)

    def test_expectations_are_checked_even_for_unchanged_results(self):
        self.new_version = "2025.8.4"
        spec = self.root / "expect.json"
        spec.write_text(json.dumps({"version": 1, "expect": [{"id": "convert-tokyo",
                        "path": "source.day_of_week", "exists": True}]}), encoding="utf-8")
        self.assertEqual(self.invoke("--expect", str(spec)), 1)

    def test_failed_stage_is_never_retried_or_treated_as_review(self):
        for stage in range(1, 5):
            with self.subTest(stage=stage):
                self.fail_at = stage
                self.steps.clear()
                self.output = self.root / f"stage-{stage}"
                self.assertEqual(self.invoke(), 1)
                self.assertEqual(len(self.steps), stage)

    def test_existing_output_is_untouched(self):
        self.output.mkdir()
        old = self.output / "report.json"
        old.write_bytes(b"previous")
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.steps, [])
        self.assertEqual(old.read_bytes(), b"previous")

    def test_policy_errors_identify_the_correct_option_before_launch(self):
        missing = self.root / "missing.json"
        for key, path, reason in (("--policy", missing, "File not found"), ("--candidate-policy", self.root, "directory"),
                                  ("--candidate-policy", self.calls, "Invalid")):
            args = ["upgrade", "--policy", str(path if key == "--policy" else POLICY),
                    "--calls", str(self.calls), "--output-dir", str(self.output)]
            if key == "--candidate-policy":
                args.extend([key, str(path)])
            with self.subTest(option=key, reason=reason), redirect_stderr(StringIO()) as errors, patch.object(
                    capture, "main") as run:
                self.assertEqual(cli.main([*args, "--old", "old", "--new", "new"]), 1)
                run.assert_not_called()
                self.assertIn(key, errors.getvalue())
                self.assertIn(reason, errors.getvalue())
                self.assertNotIn(str(self.root), errors.getvalue())

    def test_invalid_calls_stop_before_launch(self):
        self.calls = self.root / "empty.json"
        self.calls.write_text('{"version": 1, "calls": []}', encoding="utf-8")
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.steps, [])

    def test_monitoring_options_reach_both_probes(self):
        root = self.candidate.parent
        self.assertEqual(self.invoke("--watch", str(root), "--watch-content", "--timeout", "12"), 2)
        self.assertEqual(len(self.probe_options), 2)
        for options in self.probe_options:
            self.assertIn("--watch-content", options)
            self.assertEqual(Path(options[options.index("--watch") + 1]), root)
            self.assertEqual(float(options[options.index("--timeout") + 1]), 12)

    def snapshot_reports(self, *options, lang=None):
        """Replay both captured catalogs and observations through the offline CLI and read each command's public JSON."""
        self.candidate = None
        self.new_version = "2025.8.4"
        watch = self.root / "watch"
        watch.mkdir(exist_ok=True)
        output = StringIO()
        upgrade_code = self.invoke("--watch", str(watch), "--watch-content", "--json", *options, stdout=output, lang=lang)
        upgrade_report = json.loads(output.getvalue())
        self.assertEqual(upgrade_report, json.loads((self.output / "report.json").read_bytes()))
        prefix = ["--lang", lang] if lang else []
        argv = [*prefix, "--policy", str(POLICY), "--require-evidence", "--json", *options]
        for side in ("old", "new"):
            for kind in ("catalog", "observations"):
                argv.extend([f"--{side}-{kind}", str(self.output / f"{side}-{kind}.json")])
        with redirect_stdout(StringIO()) as offline:
            offline_code = drill.main(argv)
        return (("upgrade", upgrade_code, upgrade_report), ("drill", offline_code, json.loads(offline.getvalue())))

    def test_field_sources_agree_in_strict_offline_and_live_upgrade(self):
        key = "time_difference"
        good, bad = {key: "+9.0h"}, {key: "+8.0h"}
        text = {"id": "convert-tokyo", "path": key, "equals": "+9.0h"}
        checked = {**text, "source": "structured"}
        absent = {"id": "convert-tokyo", "source": "structured", "path": "missing", "exists": False}
        spec = self.root / "expect.json"
        for label, old, new, checks, code in (
            ("matched", good, good, [text, checked, absent], 0),
            ("legacy-text", bad, bad, [text], 0),
            ("both-wrong", bad, bad, [text, checked], 1),
            ("unasserted-change", good, bad, [text], 2),
            ("wrong-candidate", good, bad, [checked], 1),
            ("fixed-candidate", bad, good, [checked], 2),
            ("missing-channel", None, None, [absent], 1),
            ("present-null", good, {**good, "missing": None}, [absent], 1),
        ):
            self.output = self.root / label
            self.structured_results = {"old": old, "new": new}
            spec.write_text(json.dumps({"version": 1, "expect": checks}), encoding="utf-8")
            for name, actual, report in self.snapshot_reports("--expect", str(spec)):
                with self.subTest(case=label, command=name):
                    self.assertEqual((actual, report["status"]), (code, ("pass", "error", "review")[code]))
                    failures = report["observations"]["expectation_failures"]
                    if code == 1:
                        failure, = failures
                        self.assertEqual((failure["source"], failure["path"]), ("structured", checks[-1]["path"]))
                    else:
                        self.assertEqual(failures, [])

    def test_invalid_source_stops_before_catalog_capture(self):
        spec = self.root / "invalid.json"
        item = {"id": "convert-tokyo", "source": "structure", "path": "time_difference", "equals": "+9.0h"}
        spec.write_text(json.dumps({"version": 1, "expect": [item]}), encoding="utf-8")
        self.assertEqual(self.invoke("--expect", str(spec)), 1)
        self.assertEqual(self.steps, [])

    def test_snapshot_completeness_for_both_upgrade_commands(self):
        for lang, labels, truncated in ((None, ("Old observation: ", "New observation: "), "truncated"),
                                        ("zh", ("旧观测：", "新观测："), "截断")):
            for old_bad, new_bad in ((False, False), (True, False), (False, True), (True, True)):
                self.output = self.root / f"observation-{lang}-{old_bad}-{new_bad}"
                self.snapshot_overrides = {"old": {"truncated": old_bad}, "new": {"truncated": new_bad}}
                sides = [label for label, bad in zip(labels, (old_bad, new_bad), strict=True) if bad]
                for name, code, report in self.snapshot_reports(lang=lang):
                    with self.subTest(command=name, lang=lang, old_bad=old_bad, new_bad=new_bad):
                        self.assertEqual((code, report["status"]), (1, "error") if sides else (0, "pass"))
                        obs = report["observations"]
                        self.assertEqual({side: value["status"] for side, value in obs["evidence"].items()},
                                         {"old": "matched", "new": "matched"})
                        reasons = [item["reason"] for item in obs["expectation_failures"]]
                        self.assertEqual(len(reasons), len(sides))
                        for label, reason in zip(sides, reasons, strict=True):
                            self.assertTrue(reason.startswith(label), reason)
                            self.assertIn(truncated, reason)

    def test_forbidden_effects_still_apply_only_to_candidate(self):
        spec = self.root / "expect.json"
        spec.write_text(json.dumps({"version": 1, "forbid_effects": ["report.txt"]}), encoding="utf-8")
        for side in ("old", "new"):
            self.output = self.root / f"forbidden-{side}"
            self.snapshot_overrides = {side: {"created": ["report.txt"]}}
            for name, code, report in self.snapshot_reports("--expect", str(spec)):
                with self.subTest(command=name, side=side):
                    self.assertEqual((code, report["status"]), (1, "error") if side == "new" else (0, "pass"))
                    paths = [item["path"] for item in report["observations"]["expectation_failures"]]
                    self.assertEqual(paths, ["report.txt"] if side == "new" else [])

    def test_invalid_monitoring_or_assertion_stops_before_launch(self):
        spec = self.root / "expect.json"
        for condition, flags in (
            ({}, ["--watch-content"]),
            ({}, ["--watch", str(self.root)]),
            ({"forbid_effects": ["private"]}, []),
            ({"expect": [{"id": "unknown", "decision": "PASS"}]}, []),
        ):
            with self.subTest(condition=condition, flags=flags):
                spec.write_text(json.dumps({"version": 1, **condition}), encoding="utf-8")
                self.assertEqual(self.invoke("--expect", str(spec), *flags), 1)
                self.assertEqual(self.steps, [])
                self.assertFalse(self.output.exists())

    def test_changed_calls_or_policy_stop_before_new_probe(self):
        self.calls = self.root / "calls.json"
        for case in ("calls", "policy"):
            with self.subTest(case=case):
                self.calls.write_bytes((FIXTURES / "calls.json").read_bytes())
                self.candidate.write_bytes(POLICY.read_bytes())
                self.output = self.root / f"changed-{case}"
                self.steps.clear()
                path = self.calls if case == "calls" else self.candidate
                data = json.loads(path.read_bytes())
                if case == "calls":
                    data["calls"][0]["arguments"]["time"] = "10:00"
                else:
                    data["max_events"] = 100
                self.after_old_probe = lambda p=path, d=data: p.write_text(json.dumps(d), encoding="utf-8")
                self.assertEqual(self.invoke(), 1)
                self.assertEqual(self.steps, [("catalog", "old"), ("catalog", "new"), ("observations", "old")])

    def test_static_error_prevents_both_probes(self):
        self.new_catalog = UPGRADED
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.steps, [("catalog", "old"), ("catalog", "new")])

    def test_misplaced_or_ambiguous_options_stop_before_launch(self):
        for tail in (["--expect", "wrong.json"], ["--candidate-policy=wrong.json"], ["--watch", "."],
                     ["--json"], ["--old"], ["--new"]):
            with self.subTest(tail=tail):
                self.commands["new"] = ["other", *tail]
                self.assertEqual(self.invoke(), 1)
                self.assertEqual(self.steps, [])

    def test_explicit_forwarding_preserves_upstream_options(self):
        from agent_immunity.upgrade import _parse

        args, commands = _parse(["--policy", "p", "--calls", "c", "--output-dir", "o", "--timeout", "9",
                                 "--old", "--", "a", "--timeout", "6", "--new", "--", "b", "--json"])
        self.assertEqual(args.timeout, 9)
        self.assertFalse(args.json)
        self.assertEqual(commands, [["a", "--timeout", "6"], ["b", "--json"]])

    def test_help_describes_both_upstreams_without_loading_sdk(self):
        with patch.dict(sys.modules, {"mcp": None, "anyio": None}), redirect_stdout(StringIO()) as output:
            try:
                code = cli.main(["upgrade", "--help"])
            except SystemExit as exit_info:
                code = exit_info.code
        self.assertEqual(code, 0)
        for item in ("--old", "--new", "--output-dir"):
            self.assertIn(item, output.getvalue())
