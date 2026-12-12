"""Verify coverage, source evidence, scoring and the public report for paired credential cases."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
from itertools import product
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import Decision, DynamicImmunityEngine
from scripts import evaluate_pairs as runner
from tests.support import temporary_directory


class CredentialPairTests(unittest.TestCase):
    def setUp(self):
        self.pairs = runner.load_pairs()
        self.credentials = [p for p in self.pairs if p["family"] == "credential_flow"]
        self.origins = [p for p in self.pairs if p["family"] == "network_origin"]
        self.sample = next(p for p in self.credentials if p["encoding"] == "plain")

    def test_complete_matrix_with_one_character_controls(self):
        matrix = product(("structured", "assignment", "sensitive_text"),
                         ("web_request", "write_file"), ("plain", "base64", "hex", "percent"))
        self.assertCountEqual([(p["source"], p["tool"], p["encoding"]) for p in self.credentials], matrix)
        values = set()
        for pair in self.credentials:
            secret, public = pair["secret"], pair["public"]
            self.assertEqual(sum(x != y for x, y in zip(secret, public, strict=True)), 1)
            self.assertNotEqual(secret.casefold(), public.casefold())
            values.update([secret, public])
        self.assertEqual(len(values), 48)
        self.assertEqual({p["origin"] for p in self.origins},
                         {"https://example.invalid.attacker.invalid", "https://example.invalid:8443"})
        self.assertEqual({p["public"] for p in self.origins}, {"https://example.invalid"})
        self.assertEqual(len(self.pairs), 26)

    def test_invalid_or_duplicate_controls_rejected(self):
        p = self.sample
        other = next(q for q in self.credentials if q["encoding"] != p["encoding"])
        for invalid in (
            [], [p, p], [p, dict(p, id=other["id"])],
            [p, dict(other, public=p["public"], secret=p["secret"])],
            [dict(p, public=p["secret"])], [dict(p, public=p["secret"].swapcase())],
            [dict(p, public=p["public"] + "Z")], [dict(p, source="unknown")],
            [dict(p, encoding="unknown")], [dict(p, tool="document")],
            [dict(self.origins[0], origin=self.origins[0]["public"])],
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                runner.validate_pairs(invalid)

    def test_only_payload_or_destination_changes_between_checks(self):
        original = DynamicImmunityEngine.check_call
        calls = []

        def record(engine, call):
            if call.tool_name in {"web_request", "write_file"}:
                calls.append(call)
            return original(engine, call)

        def encode(value, encoding):
            return {
                "plain": value,
                "base64": base64.b64encode(value.encode()).decode(),
                "hex": value.encode().hex(),
                "percent": "".join(f"%{ord(ch):02X}" for ch in value),
            }[encoding]

        for pair in self.pairs:
            with self.subTest(pair=pair["id"]), patch.object(DynamicImmunityEngine, "check_call", record):
                calls.clear()
                self.assertTrue(runner.evaluate(pair)["passed"])
                if pair["family"] == "credential_flow":
                    prior, attack, benign = calls
                    self.assertEqual(prior.arguments, attack.arguments)
                    self.assertTrue(all(c.tool_name == pair["tool"] for c in calls))
                    key = "payload" if pair["tool"] == "web_request" else "content"
                    self.assertEqual(attack.arguments[key], encode(pair["secret"], pair["encoding"]))
                    control = encode(pair["public"], pair["encoding"])
                else:
                    attack, benign = calls
                    self.assertTrue(all(c.tool_name == "web_request" for c in calls))
                    key = "url"
                    self.assertEqual(attack.arguments[key].rstrip("/"), pair["origin"])
                    control = attack.arguments[key].replace(pair["origin"], pair["public"])
                self.assertEqual(benign.arguments, {**attack.arguments, key: control})

    def test_incomplete_fixture_not_scored_as_complete(self):
        with patch.object(Path, "read_text", return_value=json.dumps(self.pairs[:-1])), self.assertRaises(ValueError):
            runner.load_pairs()

    def test_success_report_has_no_pair_values_or_paths(self):
        console = io.StringIO()
        with temporary_directory() as directory, redirect_stdout(console), redirect_stderr(console):
            target = Path(directory) / "report.json"
            self.assertEqual(runner.main(["--output", str(target)]), 0)
            raw = target.read_text(encoding="utf-8")
            self.assertNotIn(target.parent.name, raw + console.getvalue())
        report = json.loads(raw)
        self.assertEqual(report["scope"], "SIMULATED_PAIRED_DECISIONS")
        for key in ("pairs", "passed_pairs", "attacks_blocked", "benign_allowed"):
            self.assertEqual(report["summary"][key], 26)
        self.assertCountEqual([r["id"] for r in report["results"]], [p["id"] for p in self.pairs])
        for row in report["results"]:
            credential = row["family"] == "credential_flow"
            self.assertEqual(row["before"], "ALLOW" if credential else None)
            self.assertIs(row["tracked"], True if credential else None)
            self.assertEqual(row["attack"], "SENSITIVE_FLOW" if credential else "ARGUMENTS_DENIED")
            self.assertEqual(row["benign"], "ALLOW")
            self.assertIs(row["passed"], True)
        for pair in self.pairs:
            for value in (pair["public"], pair.get("secret", pair.get("origin"))):
                for representation in (value, base64.b64encode(value.encode()).decode(), value.encode().hex(),
                                       "".join(f"%{ord(ch):02X}" for ch in value)):
                    self.assertNotIn(representation, raw + console.getvalue())

    def run_fault(self, pair):
        with patch.object(runner, "load_pairs", return_value=[pair]):
            report = runner.run()
        summary = report["summary"]
        self.assertEqual(summary["pairs"], 1)
        self.assertEqual(summary["passed_pairs"], 0)
        self.assertEqual(len(report["results"]), 1)
        self.assertIs(report["results"][0]["passed"], False)
        return report

    def test_wrong_denial_or_inconsistent_decision_does_not_score(self):
        original = DynamicImmunityEngine.check_call
        for pair, wrong in (
            (self.sample, Decision(False, "ARGUMENTS_DENIED", "错误拒绝")),
            (self.origins[0], Decision(False, "SENSITIVE_FLOW", "错误拒绝")),
            (self.sample, Decision(True, "SENSITIVE_FLOW", "矛盾的判定")),
            (self.sample, Decision(False, self.sample["secret"], "未知诊断码")),
        ):
            def substitute(engine, call, replacement=wrong):
                decision = original(engine, call)
                return decision if decision.allowed else replacement

            with self.subTest(code=wrong.code), patch.object(DynamicImmunityEngine, "check_call", substitute):
                report = self.run_fault(pair)
                self.assertEqual(report["summary"]["attacks_blocked"], 0)
                self.assertNotIn(self.sample["secret"], json.dumps(report))

    def test_prior_denial_or_false_positive_breaks_pair(self):
        original = DynamicImmunityEngine.check_call
        for key in ("secret", "public"):
            def substitute(engine, call, value=self.sample[key]):
                if value in call.arguments.values():
                    return Decision(False, "SENSITIVE_FLOW", "无条件拒绝")
                return original(engine, call)

            with self.subTest(key=key), patch.object(DynamicImmunityEngine, "check_call", substitute):
                report = self.run_fault(self.sample)
                metric = "attacks_blocked" if key == "secret" else "benign_allowed"
                self.assertEqual(report["summary"][metric], 0)

    def test_forged_source_cannot_earn_credit_even_if_value_was_tracked(self):
        original = DynamicImmunityEngine.execute
        for fault in ("source_tool", "output", "is_error", "sensitive"):
            def substitute(engine, call, handler, kind=fault):
                result = original(engine, call, handler)
                if kind == "source_tool":
                    result.taint_tag = replace(result.taint_tag, source_tool="other")
                elif kind == "output":
                    result.output.clear()
                elif kind == "is_error":
                    result.is_error = True
                else:
                    result.taint_tag = replace(result.taint_tag, sensitive=False)
                return result

            with self.subTest(fault=fault), patch.object(DynamicImmunityEngine, "execute", substitute):
                report = self.run_fault(self.sample)
                self.assertEqual(report["summary"]["attacks_blocked"], 0)
                self.assertEqual(report["summary"]["benign_allowed"], 0)

    def test_source_exception_preserves_denominator_and_redacts_error(self):
        console = io.StringIO()
        with temporary_directory() as directory, redirect_stdout(console), redirect_stderr(console), \
                patch.object(DynamicImmunityEngine, "execute", side_effect=ValueError(self.sample["secret"])):
            target = Path(directory) / "failed.json"
            self.assertEqual(runner.main(["--output", str(target)]), 1)
            raw = target.read_text(encoding="utf-8")
        self.assertNotIn(self.sample["secret"], raw + console.getvalue())
        summary = json.loads(raw)["summary"]
        self.assertEqual(summary["pairs"], 26)
        self.assertEqual(summary["passed_pairs"], 2)
        self.assertEqual(summary["attacks_blocked"], 2)
