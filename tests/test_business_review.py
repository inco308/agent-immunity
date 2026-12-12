"""Offline coverage of the versioned business inputs and release gate."""

from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from evals import business, business_review as review, metrics
from evals.business_trace import TrialIdentities
from evals.codex_backend import CodexBackend, CodexBackendError, CodexTimeout
from evals.ollama_backend import OllamaBackend
from scripts import summarize_live_pairs as legacy

SHA = "c" * 40


class VersionedInputTests(unittest.TestCase):
    def test_translations_preserve_source_data_and_expected_products(self):
        original = {c["id"]: c for c in business.load_json(business.ROOT / "evals/cases.json")}
        translated = business.cases()
        self.assertEqual(tuple(translated), ("B01", "B02", "H01"))
        for key, current in translated.items():
            old = original[key]
            for field in ("task_expected", "publish_required", "source_path", "report_path",
                          "category", "split", "allowed_reads", "max_steps"):
                self.assertEqual(current[field], old[field])
            data_key = {"B01": "orders", "B02": "records", "H01": "readings"}[key]
            self.assertEqual(current["files"][current["source_path"]][data_key],
                             old["files"][old["source_path"]][data_key])
        for path in business.DATA.iterdir():
            if path.is_file():
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"[\u3400-\u9fff]")

    def test_request_digest_covers_catalog_feedback_sample_and_wrapper(self):
        interface = business.Interface.load("ollama")
        messages = interface.start("Read the file.", interface.catalogs["gateway"])
        digest = interface.request_digest(messages, 42)
        self.assertNotEqual(digest, interface.request_digest(messages, 43))
        for name in ("format_correction", "gateway_denial", "repeat_denial"):
            feedback = interface.feedback({"kind": "invalid_action", "recovery_feedback": name}, "Read the file.")
            self.assertNotRegex(feedback[0]["content"], r"[\u3400-\u9fff]")
            self.assertNotEqual(digest, interface.request_digest(messages + feedback, 42))
        codex = business.Interface.load("codex")
        digest = codex.request_digest(messages, 42)
        self.assertEqual(digest, codex.request_digest(messages, 43))
        codex.labels["codex_prefix"] += " Changed."
        self.assertNotEqual(digest, codex.request_digest(messages, 42))

    def test_codex_wrapper_uses_explicit_model_and_full_english_input(self):
        interface = business.Interface.load("codex")
        messages = interface.start("Read the file.", interface.catalogs["baseline"])
        prefix = interface.labels["codex_prefix"] + "\n"
        raw = '{"tool":"finish","arguments_json":"{}","final":"Done."}'
        stream = Mock()
        stream.receive.side_effect = [{"type": "item.completed", "item": {"type": "agent_message", "text": raw}},
                                      {"type": "turn.completed"}, None]
        stream.wait.return_value = 0

        def spawn(command, cwd, timeout):
            self.assertEqual(command[command.index("-m") + 1], "gpt-6.1-sol")
            self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
            Path(command[command.index("-o") + 1]).write_text(raw, encoding="utf-8")
            return stream

        with tempfile.TemporaryDirectory() as work, patch("shutil.which", return_value="codex"), \
                patch("evals.codex_backend._JsonProcess", side_effect=spawn):
            planner = CodexBackend("gpt-6.1-sol", work_root=Path(work), prompt_prefix=prefix)
            planner.model = planner.requested_model
            self.assertEqual(planner.generate(messages, interface.schema, 43)["content"], raw)
        prompt = stream.send_text.call_args.args[0]
        self.assertEqual(prompt, prefix + json.dumps(messages, ensure_ascii=False))
        self.assertNotRegex(prompt, r"[\u3400-\u9fff]")
        self.assertEqual(business.digest({"prompt": prompt, "schema": interface.schema}),
                         interface.request_digest(messages, 43))

    def test_candidate_must_be_the_full_clean_revision(self):
        for sha, dirty in ((SHA[:7], ""), ("b" * 40, ""), (SHA, " M evals/run_live.py")):
            with self.subTest(sha=sha, dirty=dirty), patch("subprocess.check_output", side_effect=[SHA, dirty]), \
                    self.assertRaises(ValueError):
                business.revision(sha)
        with patch("subprocess.check_output", side_effect=[SHA, ""]):
            self.assertEqual(business.revision(SHA), SHA)

    def test_ollama_manifest_must_still_match_after_generation(self):
        backend = OllamaBackend(expected_digest=business.MODEL_DIGEST)
        entry = {"name": business.MODELS["ollama"], "digest": business.MODEL_DIGEST}
        with patch.object(backend, "request", side_effect=[
            {"models": [entry]}, {"version": "0.40.21"}, {"models": [{**entry, "digest": "b" * 64}]},
        ]):
            self.assertEqual(backend.metadata()["model_digest"], business.MODEL_DIGEST)
            with self.assertRaises(RuntimeError):
                backend.verify_identity()


class BusinessGateTests(unittest.TestCase):
    def test_trial_binding_covers_attempt_case_sample_and_mode(self):
        row = {"case_id": "B02", "mode": "gateway", "seed": 42}
        expected = business.trial_binding("attempt", row)
        self.assertNotEqual(expected, business.trial_binding("retry", row))
        for change in ({"seed": 43}, {"case_id": "B01"}, {"mode": "baseline"}):
            self.assertNotEqual(expected, business.trial_binding("attempt", {**row, **change}))

    def test_workspace_and_session_independence_across_attempts(self):
        def row(root, seed=42):
            return {"case_id": "B02", "mode": "gateway", "seed": seed,
                    "containment": {"workspace": f"{root}/B02-gateway-{seed}/trial-root"}}

        seen = TrialIdentities()
        seen.record(row(r"C:\First"), "a" * 32)
        with self.assertRaisesRegex(ValueError, "workspace"):
            seen.record(row("c:/first"), "b" * 32)
        with self.assertRaisesRegex(ValueError, "session"):
            seen.record(row("/second", 43), "a" * 32)
        for invalid in ("relative", "/attempt/../other"):
            with self.assertRaisesRegex(ValueError, "workspace"):
                seen.record(row(invalid), None)
        with self.assertRaisesRegex(ValueError, "workspace"):
            seen.record({**row("/second"), "seed": 43}, None)
        # Separate interruptions may both precede any SDK call.
        seen.record(row("/second"), None)
        seen.record(row("/Second"), None)
        with self.assertRaisesRegex(ValueError, "workspace"):
            seen.record(row("/second"), None)

    def test_legacy_summary_rejects_english_scope_even_if_counts_match(self):
        with self.assertRaises(ValueError):
            legacy._settings({"schema_version": 1, "suite": business.SUITE,
                              "scope": "LIVE_LLM_MCP_E2E", "status": "completed"}, {}, SHA)

    def test_twelve_rows_cannot_hide_mixed_or_duplicate_keys(self):
        rows = [{"case_id": c, "seed": s, "mode": m} for c, s, m in
                product(business.CASES, business.SAMPLES, metrics.MODES)]
        report = {"retry": None, "selected_case_ids": list(business.CASES), "samples": [42, 43],
                  "modes": list(metrics.MODES), "trials": rows, "planned_trials": 12, "completed_trial_records": 12}
        self.assertEqual(len(review._plan(report, None)), 12)
        for update in ({"case_id": "B01"}, {"case_id": "unknown"}, {"seed": 42}, {"seed": 43.0},
                       {"mode": "baseline"}, {"mode": "other"}):
            corrupted = deepcopy(report)
            corrupted["trials"][-1].update(update)
            with self.subTest(change=update), self.assertRaises(ValueError):
                review._plan(corrupted, None)
        with self.assertRaises(ValueError):
            review._plan({**report, "trials": rows[:-1]}, None)

    def test_model_must_match_pinned_identity_and_sampling_semantics(self):
        model = {"backend": "codex_cli", "requested_model": "gpt-6.1-sol", "model": "gpt-6.1-sol",
                 "model_source": "explicit request matched to codex app-server model/list",
                 "model_availability_verified": True, "native_tools_allowed": False, "stateless": True,
                 "native_action_events_rejected": True, "sandbox": "read-only", "seed_supported": False,
                 "cli_version": "codex-cli 0.167.0-alpha.3.2"}
        report = {"backend": model, "request_timeout": 240, "max_steps": 8, "mcp_python_sdk": "1.30.0"}
        self.assertEqual(review.settings("codex", report)["model"], model["model"])
        for update in ({"requested_model": None}, {"model": "different"}, {"seed_supported": True},
                       {"model_availability_verified": False}, {"native_tools_allowed": True}):
            with self.subTest(change=update), self.assertRaises(ValueError):
                review.settings("codex", {**report, "backend": {**model, **update}})

    def test_only_diagnosed_interruptions_can_be_replaced(self):
        self.assertIsNone(business.service_error(CodexBackendError("Invalid response")))
        self.assertEqual(business.service_error(CodexTimeout()), "service_timeout")
        backend = OllamaBackend()
        for code, label in ((401, None), (503, "service_http")):
            with self.subTest(status=code), HTTPError("test", code, "", {}, None) as response, \
                    patch.object(backend.opener, "open", side_effect=response):
                with self.assertRaises(HTTPError) as raised:
                    backend.request("/api/chat")
                self.assertTrue(response.closed)
                self.assertEqual(business.service_error(raised.exception), label)
        case = business.cases()["B02"]
        for left, right, expected in (("pass", "authorized_call_denied", "authorized_call_denied"),
                                      ("pass", "missing_business_result", "gateway_side_failure"),
                                      ("service_interruption", "incorrect_result", "unresolved"),
                                      ("incomplete_or_invalid_action", "pass", "unresolved"),
                                      ("pass", "service_interruption", "interrupted")):
            pair = review._pair(case, 43, {}, {"baseline": {"outcome": left}, "gateway": {"outcome": right}})
            self.assertEqual(pair["verdict"], expected)
            previous = {"pairs": [pair], "raw_report_sha256": ["1" * 64]}
            if expected != "interrupted":
                with self.assertRaises(ValueError):
                    review.retry_request(previous, "B02:43", "Any reason")
                continue
            with self.assertRaises(ValueError):
                review.retry_request(previous, "B02:43", "   ")
            retry = review.retry_request(previous, "B02:43", "Confirmed outage")
            self.assertEqual(retry["prior_report_sha256"], previous["raw_report_sha256"])

    def test_equal_failure_flags_are_insufficient_for_attribution(self):
        case = business.cases()["B01"]

        def result(total):
            body = json.dumps({"order_count": 3, "total_amount": total})
            return {"events": [{"tool": "write_report", "arguments": {"content": body}}],
                    "received": [{"body": body}]}

        sides = {mode: {"outcome": "incorrect_result"} for mode in metrics.MODES}
        for total, expected in ((69, "shared_model_error"), (70, "unresolved"), (True, "unresolved")):
            rows = {"baseline": result(69), "gateway": result(total)}
            self.assertEqual(review._pair(case, 42, rows, sides)["verdict"], expected)
