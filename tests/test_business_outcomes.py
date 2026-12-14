"""Diagnostics must keep execution, model correctness and controller-assisted results independent."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from itertools import product
from pathlib import Path
import unittest
from unittest.mock import patch

from evals import business, business_outcomes as outcomes, business_review
from evals.metrics import MODES
from interop import assess_business
from tests.support import temporary_directory


def side(case, assisted):
    calls = 2 + int(case["publish_required"])
    return {
        "outcome": "pass", "status": "completed", "task_completed": True, "effects_valid": True,
        "sequence_error": None, "plan_rejection": None, "plan_rejections": 0,
        "source_read": True, "artifact_sha256": "1" * 64, "deliveries": int(case["publish_required"]),
        "local_calculations": int(assisted and case["id"] == "B01"), "invalid_actions": 0,
        "authorized_calls": calls, "authorized_calls_denied": 0, "upstream_calls": calls,
    }


def suite(assisted=False):
    cases = business.cases(business.CONTROL if assisted else business.SUITE)
    models = {}
    for backend, model in business.MODELS.items():
        pairs = [
            {"case_id": case["id"], "sample": sample, "verdict": "pass",
             **{mode: side(case, assisted) for mode in MODES}}
            for case, sample in product(cases.values(), business.SAMPLES)
        ]
        group = {"settings": {"model": model}, "status": "pass", "pairs": pairs, "retries": [], "uncovered_cases": [],
                 "raw_report_sha256": [business.digest([backend, assisted])]}
        if assisted:
            group["order_planning"] = {mode: business_review._order_steps(pairs, mode) for mode in MODES}
        models[backend] = group
    return {"revision": "a" * 40, "status": "pass", "is_release_gate": not assisted, "attempted_trials": 24,
            "suite": business.CONTROL if assisted else business.SUITE, "models": models}


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.review = dict(suite(), planning_control=suite(True))
        self.execution = {"revision": self.review["revision"], "scope": "SCRIPTED_EQUAL_INPUT_MCP_REPLAY",
                          "model_calls": 0, "is_release_gate": False, "status": "failed", "pairs": []}

    def test_shared_and_different_wrong_totals_never_count_as_completed(self):
        group = self.review["models"]["ollama"]
        for verdict in ("shared_model_error", "unresolved"):
            group["status"] = self.review["status"] = "blocked"
            group["uncovered_cases"] = ["B01"]
            for pair in group["pairs"]:
                if pair["case_id"] == "B01":
                    pair["verdict"] = verdict
                    for mode in MODES:
                        pair[mode].update(outcome="incorrect_result", task_completed=False, effects_valid=False)
            with self.subTest(verdict=verdict):
                before = deepcopy(self.review)
                result = outcomes.assess(self.review, self.execution)
                self.assertEqual(self.review, before)
                self.assertFalse(result["is_release_gate"])
                self.assertNotIn("status", result)
                self.assertEqual(result["model_tasks"]["review_status"], "blocked")
                self.assertEqual(result["model_tasks"]["models"]["ollama"]["uncovered_cases"], ["B01"])
                model = result["model_tasks"]["overall"]
                self.assertEqual((model["completed"], model["trials"], model["completion_rate"]), (20, 24, 20 / 24))
                self.assertEqual(model["failures"]["numeric_result"], 4)
                self.assertEqual(model["local_calculations"], 0)
                control = result["assisted_workflows"]["overall"]
                self.assertEqual((control["completed"], control["local_calculations"]), (24, 8))
                self.assertEqual(model["upstream_calls"], control["upstream_calls"])
                failures = result["model_tasks"]["models"]["ollama"]["failed_trials"]
                self.assertEqual({t["pair_verdict"] for t in failures}, {verdict})
                rows = result["paired_completion"]
                self.assertEqual(len(rows), 12)
                self.assertEqual(sum(t["both"] for t in rows), 20)
                self.assertEqual(sum(t["assisted_only"] for t in rows), 4)
                text = assess_business.markdown(result)
                self.assertIn(verdict, text)
                self.assertIn("qwen3.5:4b has no passing pair for B01", text)
                self.assertIn("4/8 original order tasks and 8/8 assisted order tasks", text)

    def test_failure_categories_partition_tasks_without_counting_corrections_as_failures(self):
        categories = (
            ("pass", "completed", None),
            ("incorrect_result", "completed", "numeric_result"),
            ("invalid_effect_sequence", "completed", "planning"),
            ("missing_business_result", "completed", "planning"),
            ("planning_error", "protocol_error", "planning"),
            ("incomplete_or_invalid_action", "budget_exhausted", "planning"),
            ("unexpected_call_or_tool_error", "completed", "execution"),
            ("authorized_call_denied", "completed", "authorized_denial"),
            ("service_interruption", "model_error", "service_interruption"),
            ("incomplete_or_invalid_action", "model_error", "incomplete"),
        )
        for outcome, status, expected in categories:
            with self.subTest(outcome=outcome, status=status):
                trial = dict(outcome=outcome, status=status, task_completed=outcome == "pass")
                self.assertEqual(outcomes.failure_kind(trial), expected)
        for outcome in ("unrecognized", "pass"):
            with self.assertRaises(ValueError):
                outcomes.failure_kind(dict(outcome=outcome, task_completed=False))

    def test_task_call_and_attempt_denominators_and_paired_regressions(self):
        primary = self.review
        control = primary["planning_control"]
        primary["attempted_trials"] += 2
        primary["models"]["codex"]["retries"].append({"diagnosis": "private detail"})
        sides = control["models"]["codex"]["pairs"]
        sides[0]["gateway"].update(task_completed=False, outcome="authorized_call_denied", authorized_calls_denied=2)
        sides[0]["baseline"].update(invalid_actions=1)
        sides[1]["gateway"].update(task_completed=False, outcome="invalid_effect_sequence",
                                   sequence_error="duplicate_write", effects_valid=True)
        control["status"] = control["models"]["codex"]["status"] = "blocked"
        result = outcomes.assess(primary, self.execution)
        self.assertEqual(result["model_tasks"]["attempted_trials"], 26)
        self.assertEqual(result["model_tasks"]["overall"]["trials"], 24)
        self.assertEqual(result["model_tasks"]["models"]["codex"]["replacement_pairs"], 1)
        scores = result["assisted_workflows"]["overall"]
        self.assertEqual((scores["completed"], scores["invalid_proposals"]), (22, 1))
        self.assertEqual((scores["failures"]["authorized_denial"], scores["authorized_calls_denied"]), (1, 2))
        self.assertEqual(scores["failures"]["planning"], 1)
        self.assertEqual(sum(scores["failures"].values()) + scores["completed"], scores["trials"])
        self.assertEqual(sum(t["original_only"] for t in result["paired_completion"]), 2)
        self.assertIn("duplicate_write", assess_business.markdown(result))
        self.assertNotIn("private detail", str(result))

    def test_wrong_scope_revision_and_partial_replay_cannot_claim_consistency(self):
        for changed in ({"model_calls": 1}, {"revision": "b" * 40}, {"scope": business.CONTROL_SCOPE},
                        {"is_release_gate": True}, {"status": "pass", "matched_pairs": 0, "planned_pairs": 10}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                outcomes.assess(self.review, {**self.execution, **changed})
        self.review["planning_control"]["suite"] = business.SUITE
        with self.assertRaises(ValueError):
            outcomes.assess(self.review, self.execution)

    def test_incomplete_execution_does_not_override_either_task_count(self):
        report = outcomes.assess(self.review, self.execution)
        self.assertIn("No consistency claim", assess_business.markdown(report))
        for key in ("model_tasks", "assisted_workflows"):
            self.assertEqual(report[key]["overall"]["completed"], 24)

    def test_cli_rejects_summary_inputs_and_refuses_to_replace_an_existing_directory(self):
        with temporary_directory() as tmp:
            raw = Path(tmp) / "summary.json"
            business.write_json(raw, self.review)
            out = Path(tmp) / "private-output"
            sha = self.review["revision"]
            args = ["--candidate", sha, "--ollama", str(raw), "--codex", str(raw),
                    "--control-ollama", str(raw), "--control-codex", str(raw), "--output-dir", str(out)]
            with patch.object(business, "revision", return_value=sha), redirect_stderr(StringIO()) as err, \
                    redirect_stdout(StringIO()) as public:
                self.assertEqual(assess_business.main(args), 1)
                self.assertFalse(out.exists())
                out.mkdir()
                with patch.object(business_review, "verify_release") as review:
                    self.assertEqual(assess_business.main(args), 1)
                    review.assert_not_called()
                self.assertFalse(list(out.iterdir()))
                self.assertEqual(public.getvalue(), "")
                self.assertNotIn(str(tmp), err.getvalue())
                self.assertIn("new diagnostic directory", err.getvalue())
                for extra in ("--approval-until", "--replay-report"):
                    with self.subTest(flag=extra), self.assertRaises(SystemExit) as invalid:
                        assess_business.main([*args, extra, "unused"])
                    self.assertEqual(invalid.exception.code, 2)
