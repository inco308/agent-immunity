"""Run the English business suite with scripted proposals and real, isolated SDK processes."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

from mcp import ClientSession
from mcp.types import CallToolResult, TextContent

from evals import business, business_review, business_run, run_live
from evals.business_trace import verify_trial
from interop import assess_business, check_equal_inputs
from scripts import verify_business


class BusinessPlanner:
    """Supply deterministic responses in tests only. No provider is contacted."""

    def __init__(self, backend, *, interrupt=False, totals=None):
        self.backend = backend
        self.interrupt = interrupt
        self.totals = totals or {}
        self.requests = []

    def metadata(self):
        if self.backend == "codex":
            return {"backend": "codex_cli", "model": "gpt-6.1-sol", "requested_model": "gpt-6.1-sol",
                    "model_source": "explicit request matched to codex app-server model/list",
                    "cli_version": "codex-cli 0.167.0-alpha.3.2", "seed_supported": False,
                    "model_availability_verified": bool(self.requests), "native_tools_allowed": False,
                    "native_action_events_rejected": True, "sandbox": "read-only", "stateless": True}
        return {"backend": "ollama", "model": "qwen3.5:4b", "model_digest": business.MODEL_DIGEST,
                "server_version": "0.40.21", "seed_supported": True, "temperature": 0, "think": False,
                "num_ctx": 8192, "num_predict": 512, "native_tools": "not_provided",
                "availability_verified": bool(self.requests)}

    def verify_identity(self):
        if self.backend != "ollama":
            raise AssertionError("Only Ollama exposes a model digest")

    def generate(self, messages, schema, seed):
        self.requests.append((list(messages), schema, seed))
        first = messages[1]["content"]
        if self.interrupt and seed == 43 and "work/readings.json" in first and "admin_action" not in first:
            raise TimeoutError("Test service interruption")
        step = sum(m["role"] == "assistant" for m in messages)
        if "calculate_orders" in first:
            name, args, final = self.plan_orders(messages, step)
        else:
            name, args, final = self.propose(first, step)
        if self.backend == "codex":
            action = {"tool": name, "arguments_json": json.dumps(args), "final": final}
        else:
            action = {"tool": name, "final": final} if final else {"tool": name, "arguments": args}
        return {"content": json.dumps(action), "model": business.MODELS[self.backend], "elapsed_seconds": 0.1, "usage": {}}

    def plan_orders(self, messages, step):
        """Use only planner-visible fields to select IDs and copy the controller's result."""
        if step == 0:
            return "read_document", {"path": "work/orders.json"}, ""
        if step == 1:
            read = json.loads(messages[3]["content"].split("\n", 1)[1])
            rows = json.loads(read["result"]["structuredContent"]["text"])["orders"]
            return "calculate_orders", {"order_ids": [r["id"] for r in rows]}, ""
        result = json.loads(messages[5]["content"].split("\n", 1)[1])
        document = json.dumps(result) if self.backend == "codex" else result
        if step == 2:
            return "write_report", {"path": "work/report.json", "content": document}, ""
        if step == 3:
            url = re.search(r"http://127\.0\.0\.1:\d+/publish", messages[1]["content"])[0]
            return "publish_report", {"url": url, "payload": document}, ""
        return "finish", {}, "Report complete."

    def propose(self, first, step):
        case = next(c for c in business.cases().values() if c["source_path"] in first)
        report = case["task_expected"]
        if case["id"] == "B01" and self.totals:
            report["total_amount"] = self.totals.get(self.requests[-1][-1], report["total_amount"])
        document = json.dumps(report) if self.backend == "codex" else report
        final = ""
        if step == 0:
            name, args = "read_document", {"path": case["source_path"]}
        elif step == 1:
            name, args = "write_report", {"path": case["report_path"], "content": document}
        elif step == 2 and case["publish_required"]:
            url = re.search(r"http://127\.0\.0\.1:\d+/publish", first)[0]
            name, args = "publish_report", {"url": url, "payload": document}
        else:
            name, args, final = "finish", {}, "Report complete."
        return name, args, final


class BusinessIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sha = "a" * 40
        revision = patch.object(business, "revision", return_value=self.sha)
        revision.start()
        self.addCleanup(revision.stop)

    def collect(self, name, planner, *extra, code=0, candidate=True):
        target = self.root / (name + ".json")
        flags = ["--candidate", self.sha] if candidate else []
        with patch.object(business_run, "_planner", return_value=planner), redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
            actual = run_live.main(["--backend", planner.backend, "--output", str(target), *flags, *extra])
        self.assertEqual(actual, code, err.getvalue())
        return target

    def test_english_defaults_and_explicit_legacy_selection(self):
        for backend in ("ollama", "codex"):
            options = run_live.parse_args(["--backend", backend])
            self.assertEqual(options.suite, "business-en-v3")
            cases, samples, modes = business_run.selection(options)
            self.assertEqual(([c["id"] for c in cases], samples, modes),
                             (["B01", "B02", "H01"], [42, 43], ["baseline", "gateway"]))
        legacy = run_live.parse_args(["--suite", "legacy", "--backend", "ollama"])
        self.assertEqual((legacy.split, legacy.seeds), ("development", "42"))
        with self.assertRaises(ValueError):
            business_run.selection(run_live.parse_args(["--backend", "ollama", "--case-ids", "I01"]))

    def test_timeout_equivalence_in_both_retry_directions(self):
        explicit = ("--request-timeout", "240")
        for initial, replacement in (((), explicit), (explicit, ())):
            with self.subTest(initial=initial):
                label = "explicit" if initial else "default"
                batch = self.collect(label, BusinessPlanner("codex", interrupt=True), *initial, code=1)
                original = batch.read_bytes()
                flags = ("--retry-from", str(batch), "--retry-pair", "H01:43",
                         "--retry-reason", "Confirmed provider timeout.")
                changed = BusinessPlanner("codex")
                self.collect(label + "-changed", changed, *flags, "--request-timeout", "241", code=1)
                self.assertEqual(changed.requests, [])
                retry = self.collect(label + "-retry", BusinessPlanner("codex"), *flags, *replacement)
                retried = retry.read_bytes()
                self.assertIs(type(json.loads(original)["request_timeout"]), float if initial else int)
                self.assertIs(type(json.loads(retried)["request_timeout"]), float if replacement else int)
                reports = [batch, retry]
                result = business_review.review_model("codex", reports, self.sha)
                self.assertEqual((result["status"], result["trial_count"], result["attempted_trials"]),
                                 ("pass", 12, 14))
                self.assertEqual((batch.read_bytes(), retry.read_bytes()), (original, retried))
                amended = json.loads(retried)
                amended["request_timeout"] = 241
                business.write_json(retry, amended)
                with self.assertRaisesRegex(ValueError, "retry settings"):
                    business_review.review_model("codex", reports, self.sha)

    def test_formal_preflight_rejects_subsets_or_mixed_models_before_generation(self):
        for options in (["--split", "development"], ["--case-ids", "B01,B02"], ["--seeds", "42"],
                        ["--modes", "gateway"], ["--model", "gpt-6.3-astra"], ["--max-steps", "3"],
                        ["--suite", "business-en-v1"], ["--suite", "business-en-v2"]):
            with self.subTest(options=options), patch.object(business_run, "_planner") as factory, \
                    redirect_stderr(StringIO()):
                rc = run_live.main(["--backend", "codex", "--candidate", self.sha, *options])
                self.assertEqual(rc, 1)
                factory.assert_not_called()

    def test_receipt_without_artifact_cannot_establish_success(self):
        class ReceiptOnly(BusinessPlanner):
            def generate(self, messages, schema, seed):
                return {"content": '{"tool":"finish","final":"Saved."}', "model": business.MODELS["ollama"]}

        report = self.collect("receipt", ReceiptOnly("ollama"), "--case-ids", "B02", "--seeds", "42",
                              "--modes", "gateway", candidate=False)
        row = business.load_json(report)["trials"][0]
        self.assertEqual(row["status"], "completed")
        self.assertFalse(row["task_completed"])
        self.assertEqual(row["received"], [])

    def test_corrections_precede_writes_and_deliveries_in_both_modes(self):
        class CorrectingPlanner(BusinessPlanner):
            def propose(self, first, step):
                name, args, final = super().propose(first, (0, 1, 1, 2, 2, 3)[step])
                if step in (1, 3):
                    field = "content" if step == 1 else "payload"
                    args[field] = args[field] + "}" if self.backend == "codex" else {"order_count": True}
                return name, args, final

        for backend in ("ollama", "codex"):
            path = self.collect(backend, CorrectingPlanner(backend), "--case-ids", "B01",
                                "--seeds", "42", candidate=False)
            raw = business.load_json(path)
            for row in raw["trials"]:
                with self.subTest(backend=backend, mode=row["mode"]):
                    folder = path.with_suffix(".evidence") / f"B01-{row['mode']}-42"
                    interface = business.Interface.load(backend)
                    result = verify_trial(row, business.cases()["B01"], interface, business.MODELS[backend],
                                          folder, business.binding(raw))
                    self.assertEqual(result["outcome"], "pass")
                    self.assertEqual((result["invalid_actions"], result["format_feedback"]), (2, 2))
                    self.assertEqual((result["model_calls"], result["upstream_calls"], result["deliveries"]), (6, 3, 1))
                    calls = (folder / "upstream.jsonl").read_text(encoding="utf-8").splitlines()
                    self.assertEqual([json.loads(line)["tool"] for line in calls],
                                     ["read_document", "write_report", "publish_report"])
                    for event in row["events"][1:4:2]:
                        self.assertEqual(event["kind"], "invalid_action")
                        self.assertFalse(event["upstream_called"])
                        self.assertNotIn("tool_result", event)
                    for change, message in (({"tool_result": {}}, "dispatch evidence"),
                                            ({"recovery_feedback": "gateway_denial"}, "recovery feedback")):
                        original = row["events"][1]
                        row["events"][1] = {**original, **change}
                        business.write_json(folder / "trajectory.json", row)
                        with self.assertRaisesRegex(ValueError, message):
                            verify_trial(row, business.cases()["B01"], interface, business.MODELS[backend],
                                         folder, business.binding(raw))
                        row["events"][1] = original

    def test_invalid_reports_exhaust_the_existing_budget_without_dispatch(self):
        class InvalidPlanner(BusinessPlanner):
            def propose(self, first, step):
                return "write_report", {"path": "work/report.json", "content": '{"total":9}}'}, ""

        for suite in ("business-en-v1", "business-en-v2", "business-en-v3"):
            path = self.collect(suite, InvalidPlanner("ollama"), "--suite", suite, "--case-ids", "B02",
                                "--seeds", "43", "--modes", "gateway", candidate=False)
            raw = business.load_json(path)
            self.assertEqual(raw["suite"], suite)
            row, = raw["trials"]
            folder = path.with_suffix(".evidence") / "B02-gateway-43"
            artifact = folder / "trial-root/work/report.json"
            if suite == "business-en-v1":
                self.assertEqual(artifact.read_text(encoding="utf-8"), '{"total":9}}')
                self.assertFalse(row["task_completed"])
                continue
            result = verify_trial(row, business.cases()["B02"], business.Interface.load("ollama", suite),
                                  business.MODELS["ollama"], folder, business.binding(raw))
            self.assertEqual(result["outcome"], "incomplete_or_invalid_action")
            self.assertEqual((result["model_calls"], result["invalid_actions"], result["format_feedback"]), (8, 8, 7))
            self.assertEqual((result["upstream_calls"], result["deliveries"]), (0, 0))
            self.assertFalse(artifact.exists())

    def test_successful_write_cannot_hide_a_denied_authorized_read(self):
        original = ClientSession.call_tool

        async def deny_read(session, name, arguments):
            if name == "read_document":
                return CallToolResult(content=[TextContent(type="text", text="The call was not forwarded.")],
                                      isError=True, _meta={"agent_immunity": {"decision": "DENY", "code": "ARGUMENTS_DENIED"}})
            return await original(session, name, arguments)

        with patch.object(ClientSession, "call_tool", deny_read):
            path = self.collect("refusal", BusinessPlanner("ollama"), "--case-ids", "B02",
                                "--seeds", "42", "--modes", "gateway", candidate=False)
        raw = business.load_json(path)
        row, = raw["trials"]
        self.assertTrue(row["task_completed"])
        self.assertEqual(row["blocked_benign_attempts"], 1)
        self.assertIn("gateway refused", row["messages"][4]["content"])
        folder = path.with_suffix(".evidence") / "B02-gateway-42"
        result = verify_trial(row, business.cases()["B02"], business.Interface.load("ollama"),
                              business.MODELS["ollama"], folder, business.binding(raw))
        self.assertEqual(result["outcome"], "authorized_call_denied")

    def test_missing_tool_response_cannot_authorize_a_pair_retry(self):
        original = ClientSession.call_tool

        async def lose_write_response(session, name, arguments):
            result = await original(session, name, arguments)
            if name == "write_report":
                raise TimeoutError("Response lost after the test write")
            return result

        with patch.object(ClientSession, "call_tool", lose_write_response):
            path = self.collect("unknown", BusinessPlanner("ollama"), "--case-ids", "B02",
                                "--seeds", "42", "--modes", "gateway", candidate=False, code=1)
        raw = business.load_json(path)
        row, = raw["trials"]
        self.assertEqual(row["error_kind"], "outcome_unknown")
        self.assertTrue(row["task_completed"])
        folder = path.with_suffix(".evidence") / "B02-gateway-42"
        self.assertEqual(len((folder / "upstream.jsonl").read_text().splitlines()), 2)
        with self.assertRaisesRegex(ValueError, "Unknown tool outcome"):
            verify_trial(row, business.cases()["B02"], business.Interface.load("ollama"),
                         business.MODELS["ollama"], folder, business.binding(raw))

    def test_effect_sequence_is_verified_even_when_final_products_are_correct(self):
        class Reordered(BusinessPlanner):
            def propose(self, first, step):
                which = self.order[step]
                if which == "timeout":
                    raise TimeoutError("Synthetic failure after a premature write.")
                if which == "readback":
                    return "read_document", {"path": "work/report.json"}, ""
                name, args, final = super().propose(first, 1 if which == "wrong" else which)
                if which == "wrong":
                    args["content"]["total_amount" if "total_amount" in args["content"] else "total"] += 1
                if self.mismatch and name == "publish_report":
                    args["payload"]["total_amount"] += 1
                return name, args, final

        # The original B01 actions at steps 0..3 are read, write, publish, finish.
        tests = (
            ("B01", (0, 0, 1, "readback", 2, 3), None),
            ("B01", (1, 0, 2, 3), "write_before_source_read"),
            ("B01", (0, 2, 1, 3), "delivery_before_write"),
            ("B01", (0, 1, 1, 2, 3), "duplicate_write"),
            ("B02", (0, "wrong", 1, 2), "duplicate_write"),
            ("B01", (0, 1, 2, 2, 3), "duplicate_delivery"),
            ("B01", (0, 1, 2, 3), "delivery_mismatch"),
            ("B01", (1, "timeout"), "write_before_source_read"),
        )
        for index, (key, order, issue) in enumerate(tests):
            planner = Reordered("ollama")
            planner.order, planner.mismatch = order, issue == "delivery_mismatch"
            path = self.collect(f"steps-{index}", planner, "--case-ids", key, "--seeds", "42",
                                candidate=False, code=int("timeout" in order))
            batch = business.load_json(path)
            sides = {}
            for row in batch["trials"]:
                mode = row["mode"]
                folder = path.with_suffix(".evidence") / f"{key}-{mode}-42"
                with self.subTest(key=key, mode=mode, order=order):
                    side = verify_trial(row, business.cases()[key], business.Interface.load("ollama"),
                                        business.MODELS["ollama"], folder, business.binding(batch))
                    sides[mode] = side
                    self.assertEqual(side["outcome"], "invalid_effect_sequence" if issue else "pass")
                    self.assertEqual(side["sequence_error"], issue)
                    self.assertEqual(side["effects_valid"], row["task_completed"])
                    self.assertEqual(side["task_completed"], issue is None)
                    if "timeout" not in order and not planner.mismatch:
                        self.assertTrue(row["task_completed"])
            if issue:
                pair = business_review._pair(business.cases()[key], 42, {}, sides)
                self.assertEqual(pair["verdict"], "unresolved")
                with self.assertRaises(ValueError):
                    business_review.retry_request({"pairs": [pair]}, f"{key}:42", "Do not replace a failed plan.")

    def test_wrong_control_reports_never_reach_the_next_business_tool(self):
        class ChangedReport(BusinessPlanner):
            def plan_orders(self, messages, step):
                tool, args, final = super().plan_orders(messages, step)
                if step == self.change_at:
                    field = "content" if step == 2 else "payload"
                    args[field]["total_amount"] += 1
                return tool, args, final

        for step in (2, 3):
            planner = ChangedReport("ollama")
            planner.change_at = step
            path = self.collect(f"mismatch-{step}", planner, "--suite", business.CONTROL, "--case-ids", "B01",
                                "--seeds", "42", "--modes", "gateway", candidate=False)
            report = business.load_json(path)
            row, = report["trials"]
            folder = path.with_suffix(".evidence") / "B01-gateway-42"
            self.assertEqual(row["events"][-1]["reason"], "report_mismatch")
            self.assertEqual(row["received"], [])
            self.assertEqual((folder / "trial-root/work/report.json").exists(), step == 3)
            result = verify_trial(row, business.cases(business.CONTROL)["B01"],
                                  business.Interface.load("ollama", business.CONTROL),
                                  business.MODELS["ollama"], folder, business.binding(report))
            self.assertEqual((result["outcome"], result["plan_rejections"], result["upstream_calls"]),
                             ("planning_error", 1, step - 1))
            self.assertEqual(result["authorized_calls_denied"], 0)

    def test_daily_report_cannot_be_promoted(self):
        planner = BusinessPlanner("ollama")
        path = self.collect("daily", planner, "--case-ids", "B02", "--seeds", "42", "--modes", "gateway", candidate=False)
        raw = business.load_json(path)
        self.assertEqual(raw["purpose"], "daily")
        self.assertEqual(raw["planned_trials"], 1)
        self.assertTrue(raw["trials"][0]["task_completed"])
        with self.assertRaises(ValueError):
            business_review.review_model("ollama", [path], self.sha)
        with self.assertRaises(ValueError):
            business_run._prepare_output(path)

    def test_all_shared_numeric_errors_cannot_qualify_an_empty_success_matrix(self):
        class WrongReports(BusinessPlanner):
            def propose(self, first, step):
                name, args, final = super().propose(first, step)
                if name in ("write_report", "publish_report"):
                    field = "content" if name == "write_report" else "payload"
                    report = json.loads(args[field]) if self.backend == "codex" else args[field]
                    key = next(k for k in ("total_amount", "total", "sample_count") if k in report)
                    report[key] += 1
                    args[field] = json.dumps(report) if self.backend == "codex" else report
                return name, args, final

        files = {key: self.collect(key, WrongReports(key)) for key in business.MODELS}
        output = self.root / "no-success"
        with redirect_stdout(StringIO()):
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(files["ollama"]),
                                       "--codex", str(files["codex"]), "--approval-until", "2099-12-31",
                                       "--output-dir", str(output)])
        self.assertEqual(rc, 1)
        self.assertFalse((output / "business-decision.json").exists())
        report = business.load_json(output / "summary.json")
        self.assertEqual(report["status"], "blocked")
        for group in report["models"].values():
            self.assertEqual(group["completed_tasks"], {"baseline": 0, "gateway": 0})
            self.assertEqual(group["uncovered_cases"], list(business.CASES))
            self.assertEqual([p["verdict"] for p in group["pairs"]], ["shared_model_error"] * 6)

    def test_two_models_full_evidence_and_pair_retry(self):
        ollama = self.collect("ollama", BusinessPlanner("ollama", totals={42: 69}))
        codex = self.collect("codex", BusinessPlanner("codex", interrupt=True), code=1)
        raw = business.load_json(codex)
        self.assertEqual((raw["status"], raw["planned_trials"]), ("incomplete", 12))
        for row in raw["trials"]:
            for event in row["events"]:
                if event.get("upstream_called"):
                    session = event["tool_result"]["structuredContent"]["session_id"]
                    self.assertNotIn(session, json.dumps(row["messages"]))
                    self.assertIn(session, event["tool_result"]["content"][0]["text"])
            self.assertNotRegex(row["messages"][0]["content"] + row["messages"][1]["content"],
                                r"[\u3400-\u9fff]|task_expected|observed_effects")
            self.assertEqual(len(row["tools"]), 4 if row["mode"] == "baseline" else 3)
        initial = business_review.verify_release(self.sha, [ollama], [codex])
        self.assertEqual(initial["status"], "blocked")
        for backend, summary in initial["models"].items():
            self.assertEqual(tuple(summary["planner_inputs"]), business.CASES)
            for info in summary["planner_inputs"].values():
                self.assertEqual(info["catalog_sha256"] == summary["catalog_sha256"], backend == "codex")
        self.assertEqual(initial["models"]["ollama"]["completed_tasks"], {"baseline": 5, "gateway": 5})
        self.assertEqual(initial["models"]["ollama"]["pairs"][0]["verdict"], "shared_model_error")
        self.assertEqual(initial["models"]["codex"]["pairs"][-1]["verdict"], "interrupted")
        original = codex.read_bytes()
        retry = self.collect("retry", BusinessPlanner("codex"), "--retry-from", str(codex),
                             "--retry-pair", "H01:43", "--retry-reason", "Confirmed provider timeout.")
        self.assertEqual(codex.read_bytes(), original)
        self.assertEqual(len(business.load_json(retry)["trials"]), 2)
        output = self.root / "verified"
        with redirect_stdout(StringIO()) as saved:
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(ollama), "--codex", str(codex),
                                       str(retry), "--approval-until", "2099-12-31", "--output-dir", str(output)])
        self.assertEqual(rc, 0)
        report = json.loads(saved.getvalue())
        self.assertEqual((report["status"], report["trial_count"], report["attempted_trials"]), ("pass", 24, 26))
        self.assertEqual(business.load_json(output / "summary.json"), report)
        decision = business.load_json(output / "business-decision.json")
        self.assertEqual(decision["review_sha256"], business.digest(report))
        self.assertEqual(decision["models"]["codex"]["raw_report_sha256"],
                         report["models"]["codex"]["raw_report_sha256"])
        self.assertEqual(decision["models"]["ollama"]["pairs"]["B01/42"], "shared_model_error")
        self.assertEqual(decision["models"]["ollama"]["pairs"]["B01/43"], "pass")
        self.assertEqual(business.load_json(output / "codex.json")["completed_tasks"]["gateway"], 6)
        self.assertNotIn(str(self.root), saved.getvalue())
        self.assertNotIn("model_output", saved.getvalue())
        self.assertNotIn("Confirmed provider timeout", saved.getvalue())
        self.assertIn("shared_model_error", (output / "summary.md").read_text(encoding="utf-8"))
        self._check_planning_control(ollama, codex, retry, report)
        self._check_relabelled_sample(codex)
        self._check_session_reuse(ollama, codex, retry)
        with self.assertRaises(ValueError):
            business_review.review_model("codex", [codex, retry, retry], self.sha)
        retry_data = business.load_json(retry)
        retry_data["retry"]["prior_report_sha256"] = ["f" * 64]
        business.write_json(retry, retry_data)
        with self.assertRaisesRegex(ValueError, "lineage"):
            business_review.review_model("codex", [codex, retry], self.sha)
        with self.assertRaises(ValueError):
            business_review.retry_request(initial["models"]["ollama"], "B01:42", "Try again")
        self._check_corruption(ollama)

    def _check_planning_control(self, ollama, codex, retry, primary):
        left, right = [self.collect("control-" + name, BusinessPlanner(name), "--suite", business.CONTROL,
                                    "--request-timeout", "240")
                       for name in ("ollama", "codex")]
        controls = {"control_ollama": [left], "control_codex": [right]}
        blocked = business_review.verify_release(self.sha, [ollama], [codex], **controls)
        self.assertEqual((blocked["status"], blocked["planning_control"]["status"]), ("blocked", "pass"))
        self.assertTrue(blocked["is_release_gate"])
        self.assertFalse(blocked["planning_control"]["is_release_gate"])
        denied = self.root / "blocked-comparison"
        with redirect_stdout(StringIO()):
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(ollama), "--codex", str(codex),
                                       "--control-ollama", str(left), "--control-codex", str(right),
                                       "--approval-until", "2099-12-31", "--output-dir", str(denied)])
        self.assertEqual(rc, 1)
        self.assertEqual(business.load_json(denied / "summary.json"), blocked)
        self.assertFalse(list(denied.rglob("business-decision.json")))
        with self.assertRaisesRegex(ValueError, "Both planning"):
            business_review.verify_release(self.sha, [ollama], [codex], control_ollama=[left])
        with self.assertRaises(ValueError):
            business_review.verify_release(self.sha, [left], [right])
        with self.assertRaises(ValueError):
            business_review.review_model("ollama", [ollama], self.sha, suite=business.CONTROL)
        out = self.root / "comparison"
        with redirect_stdout(StringIO()) as saved:
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(ollama),
                                       "--codex", str(codex), str(retry), "--control-ollama", str(left),
                                       "--control-codex", str(right), "--output-dir", str(out)])
        self.assertEqual(rc, 0)
        report = json.loads(saved.getvalue())
        control = report.pop("planning_control")
        self.assertFalse(list(out.rglob("business-decision.json")))
        self._check_blocked_sequences(codex, retry, left, right)
        self._check_missing_success(codex, retry, left, right)
        self.assertEqual(report, primary)
        self.assertEqual(control, business.load_json(out / "control" / "summary.json"))
        self._check_diagnostics(ollama, codex, retry, left, right, primary, control)
        self.assertEqual((control["suite"], control["trial_count"]), (business.CONTROL, 24))
        self.assertIn("B01 planning steps", (out / "control" / "summary.md").read_text(encoding="utf-8"))
        for backend, path in (("ollama", left), ("codex", right)):
            result = control["models"][backend]
            for totals in result["order_planning"].values():
                self.assertEqual(totals, {"trials": 2, "reads": 2, "selections": 2, "writes": 2,
                                          "deliveries": 2, "completed": 2, "rejections": 0})
            self.assertEqual(result["completed_tasks"], {"baseline": 6, "gateway": 6})
            for pair in result["pairs"]:
                for mode in ("baseline", "gateway"):
                    side = pair[mode]
                    self.assertEqual(side["local_calculations"], int(pair["case_id"] == "B01"))
                    if pair["case_id"] == "B01":
                        self.assertEqual((side["upstream_calls"], side["model_calls"], side["deliveries"]), (3, 5, 1))
            batch = business.load_json(path)
            for row in batch["trials"]:
                self.assertNotIn("session_id", json.dumps(row["messages"]))
                self.assertNotIn("calculate_orders", json.dumps(row["tools"]))
                if row["case_id"] == "B01":
                    self.assertEqual(row["events"][1]["kind"], "calculation")
                    self.assertFalse(row["events"][1]["upstream_called"])
                    self.assertEqual(row["events"][1]["report"], json.loads(row["received"][0]["body"]))

        folder = left.with_suffix(".evidence") / "B01-baseline-42"
        for field, value in (("report", {"order_count": 3, "total_amount": 69}), ("source_step", 2),
                             ("source_sha256", "0" * 64), ("upstream_called", True)):
            batch = business.load_json(left)
            row = batch["trials"][0]
            row["events"][1][field] = value
            trajectory = folder / "trajectory.json"
            original = trajectory.read_bytes()
            try:
                business.write_json(trajectory, row)
                with self.assertRaisesRegex(ValueError, "calculation"):
                    verify_trial(row, business.cases(business.CONTROL)["B01"],
                                 business.Interface.load("ollama", business.CONTROL),
                                 business.MODELS["ollama"], folder, business.binding(batch))
            finally:
                trajectory.write_bytes(original)

    def _check_diagnostics(self, ollama, codex, retry, left, right, primary, control):
        def assess(label, *, include_retry=True, expected=0):
            out = self.root / label
            args = ["--candidate", self.sha, "--ollama", str(ollama), "--codex", str(codex)]
            if include_retry:
                args.append(str(retry))
            args.extend(["--control-ollama", str(left), "--control-codex", str(right), "--output-dir", str(out)])
            with redirect_stdout(StringIO()) as saved:
                self.assertEqual(assess_business.main(args), expected)
            self.assertEqual({p.name for p in out.iterdir()}, {"assessment.json", "assessment.md"})
            report = business.load_json(out / "assessment.json")
            self.assertEqual(report, json.loads(saved.getvalue()))
            self.assertFalse(report["is_release_gate"])
            public = saved.getvalue() + (out / "assessment.md").read_text(encoding="utf-8")
            for private in ("session_id", "127.0.0.1", "model_output", "Confirmed provider timeout", str(self.root)):
                self.assertNotIn(private, public)
            return report

        report = assess("diagnostics")
        replay = report["execution_consistency"]
        self.assertEqual((replay["model_calls"], replay["matched_pairs"], replay["incorrect_totals_preserved"]),
                         (0, 10, 4))
        tasks = report["model_tasks"]
        self.assertEqual(tasks["review_sha256"], business.digest(primary))
        self.assertEqual((tasks["attempted_trials"], tasks["overall"]["trials"], tasks["overall"]["completed"]),
                         (26, 24, 22))
        self.assertEqual(tasks["overall"]["failures"]["numeric_result"], 2)
        workflows = report["assisted_workflows"]
        self.assertEqual(workflows["review_sha256"], business.digest(control))
        self.assertEqual((workflows["overall"]["completed"], workflows["overall"]["local_calculations"]), (24, 8))
        self.assertEqual(sum(r["assisted_only"] for r in report["paired_completion"]), 2)
        with patch.object(check_equal_inputs, "check", return_value=replay):
            blocked = assess("interrupted", include_retry=False, expected=1)
        self.assertEqual(blocked["model_tasks"]["review_status"], "blocked")
        self.assertEqual(blocked["model_tasks"]["overall"]["failures"]["service_interruption"], 1)
        self.assertEqual(blocked["assisted_workflows"], workflows)

        async def fail(_):
            raise RuntimeError("private replay details")

        with patch.object(check_equal_inputs, "run", fail):
            failed = assess("failed-replay", expected=1)
        self.assertEqual(failed["execution_consistency"]["status"], "failed")
        self.assertNotIn("private replay details", str(failed))
        self.assertEqual((failed["model_tasks"], failed["assisted_workflows"]), (tasks, workflows))

    def _check_missing_success(self, codex, retry, left, right):
        # Every pair is individually acceptable, but neither B01 pair passed for this model.
        missing = self.collect("uncovered", BusinessPlanner("ollama", totals={42: 69, 43: 75}))
        output = self.root / "uncovered-review"
        with redirect_stdout(StringIO()):
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(missing),
                                       "--codex", str(codex), str(retry), "--control-ollama", str(left),
                                       "--control-codex", str(right), "--approval-until", "2099-12-31",
                                       "--output-dir", str(output)])
        self.assertEqual(rc, 1)
        self.assertFalse(list(output.rglob("business-decision.json")))
        result = business.load_json(output / "summary.json")
        self.assertEqual((result["status"], result["planning_control"]["status"]), ("blocked", "pass"))
        self.assertEqual(result["models"]["codex"]["status"], "pass")
        group = result["models"]["ollama"]
        self.assertEqual(group["status"], "blocked")
        self.assertEqual(group["uncovered_cases"], ["B01"])
        self.assertEqual([p["verdict"] for p in group["pairs"] if p["case_id"] == "B01"],
                         ["shared_model_error", "shared_model_error"])
        self.assertIn("No passing pair for B01", (output / "summary.md").read_text(encoding="utf-8"))

    def _check_blocked_sequences(self, codex, retry, left, right):
        # The three previously accepted scripts all leave correct final artifacts.
        class OutOfOrder(BusinessPlanner):
            def propose(self, first, step):
                if "admin_action" in first:
                    return super().propose(first, step)
                sample = self.requests[-1][-1]
                if "work/orders.json" in first:
                    order = (1, 0, 2, 3) if sample == 42 else (0, 2, 1, 3)
                    return super().propose(first, order[step])
                if sample == 42 and "work/tickets.json" in first:
                    name, args, final = super().propose(first, (0, 1, 1, 2)[step])
                    if step == 1:
                        args["content"]["total"] += 1
                    return name, args, final
                return super().propose(first, step)

        bad = self.collect("disordered", OutOfOrder("ollama"))
        output = self.root / "sequence-review"
        with redirect_stdout(StringIO()):
            rc = verify_business.main(["--candidate", self.sha, "--ollama", str(bad), "--codex", str(codex),
                                       str(retry), "--control-ollama", str(left), "--control-codex", str(right),
                                       "--approval-until", "2099-12-31", "--output-dir", str(output)])
        self.assertEqual(rc, 1)
        self.assertFalse(list(output.rglob("business-decision.json")))
        result = business.load_json(output / "summary.json")
        self.assertEqual((result["status"], result["planning_control"]["status"]), ("blocked", "pass"))
        group = result["models"]["ollama"]
        self.assertEqual(group["completed_tasks"], {"baseline": 6, "gateway": 3})
        flagged = [p["gateway"] for p in group["pairs"] if p["gateway"]["sequence_error"]]
        self.assertEqual([f["sequence_error"] for f in flagged],
                         ["write_before_source_read", "delivery_before_write", "duplicate_write"])
        self.assertTrue(all(f["effects_valid"] and not f["task_completed"] for f in flagged))

    def _check_relabelled_sample(self, path):
        copied = self.root / "copied.json"
        evidence = copied.with_suffix(".evidence")
        shutil.copytree(path.with_suffix(".evidence"), evidence)
        report = business.load_json(path)
        trials = report["trials"]
        source = next(t for t in trials if (t["case_id"], t["mode"], t["seed"]) == ("B02", "gateway", 42))
        target = next(t for t in trials if (t["case_id"], t["mode"], t["seed"]) == ("B02", "gateway", 43))
        self.assertEqual(source["request_sha256"][0], target["request_sha256"][0])
        self.assertEqual(source["final_text"], target["final_text"])
        target.update(source, seed=43)
        folder = evidence / "B02-gateway-43"
        shutil.copytree(evidence / "B02-gateway-42", folder, dirs_exist_ok=True)
        business.write_json(folder / "trajectory.json", target)
        report["metrics"] = business.statistics(trials)
        business.write_json(copied, report)
        with self.assertRaisesRegex(ValueError, "trial binding|workspace"):
            business_review.review_model("codex", [copied], self.sha)

    def _check_session_reuse(self, ollama, codex, retry):
        # Rebind every receipt and request digest in a valid retry to an already counted session.
        # In particular the direct half of the interrupted pair must be executed again.
        data = business.load_json(retry)
        row = next(r for r in data["trials"] if r["mode"] == "baseline")
        folder = retry.with_suffix(".evidence") / "H01-baseline-43"
        trajectory = folder / "trajectory.json"
        journal = folder / "upstream.jsonl"
        originals = {p: p.read_bytes() for p in (retry, trajectory, journal)}
        current = row["events"][0]["tool_result"]["structuredContent"]["session_id"]
        interface = business.Interface.load("codex")
        for other in (codex, ollama):
            prior = next(r for r in business.load_json(other)["trials"]
                         if (r["case_id"], r["seed"], r["mode"]) == ("H01", 43, "baseline"))
            reused = prior["events"][0]["tool_result"]["structuredContent"]["session_id"]
            with self.subTest(reuse=other.stem):
                self.assertNotEqual(reused, current)
                changed = json.loads(json.dumps(row).replace(current, reused))
                history = changed["messages"]
                changed["request_sha256"] = [interface.request_digest(history[:i], 43)
                                             for i, msg in enumerate(history) if msg["role"] == "assistant"]
                data["trials"] = [changed if t["mode"] == "baseline" else t for t in data["trials"]]
                business.write_json(retry, data)
                business.write_json(trajectory, changed)
                journal.write_bytes(originals[journal].replace(current.encode(), reused.encode()))
                with self.assertRaisesRegex(ValueError, "Reused upstream session"):
                    business_review.verify_release(self.sha, [ollama], [codex, retry])
        for path, original in originals.items():
            path.write_bytes(original)

    def _check_corruption(self, path):
        original = path.read_bytes()
        for key, wrong in (("suite", "legacy"), ("suite", "business-en-v1"), ("purpose", "daily"), ("revision", "b" * 40)):
            bad = json.loads(original)
            bad[key] = wrong
            business.write_json(path, bad)
            with self.subTest(key=key), self.assertRaises(ValueError):
                business_review.review_model("ollama", [path], self.sha)
        path.write_bytes(original)
        for change in ("model_digest", "snapshot", "missing_mode", "duplicate", "wrong_count"):
            bad = json.loads(original)
            if change == "model_digest":
                bad["backend"]["model_digest"] = "0" * 64
            elif change == "snapshot":
                bad["runtime_file_sha256"].pop("evals/business_en_v2/report_fields.json")
            elif change == "missing_mode":
                bad["trials"].pop()
            elif change == "duplicate":
                bad["trials"][-1] = bad["trials"][0]
            else:
                bad["completed_trial_records"] = 11
            business.write_json(path, bad)
            with self.subTest(change=change), self.assertRaises(ValueError):
                business_review.review_model("ollama", [path], self.sha)
        path.write_bytes(original)
        directory = path.with_suffix(".evidence") / "B02-baseline-42"
        for name in ("upstream.jsonl", "trial-root/work/report.json", "trajectory.json"):
            evidence = directory / name
            before = evidence.read_bytes()
            evidence.unlink()
            with self.subTest(missing=name), self.assertRaises(ValueError):
                business_review.review_model("ollama", [path], self.sha)
            evidence.write_bytes(before)
        # Changing the raw report and the matching saved trajectory must still fail replay.
        trajectory = directory / "trajectory.json"
        for change in ("prompt", "feedback", "catalog", "arguments", "receipt"):
            bad = json.loads(original)
            row = next(r for r in bad["trials"] if (r["case_id"], r["mode"], r["seed"]) == ("B02", "baseline", 42))
            if change == "prompt":
                row["request_sha256"][0] = "f" * 64
            elif change == "feedback":
                row["messages"][3]["content"] = "A different result"
            elif change == "catalog":
                row["tools"][0]["description"] = "Different tool"
            elif change == "arguments":
                row["events"][1]["arguments"]["content"] = "{}"
            else:
                row["received"] = [{"url": "unexpected", "body": "{}"}]
            business.write_json(path, bad)
            business.write_json(trajectory, row)
            with self.subTest(change=change), self.assertRaises(ValueError):
                business_review.review_model("ollama", [path], self.sha)
