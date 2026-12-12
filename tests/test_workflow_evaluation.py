"""Use unexpected responses to test scoring. Separate evaluations cover real processes and loopback traffic."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from queue import Empty
import unittest
from unittest.mock import patch

from scripts import evaluate_workflows as runner
from tests.support import DATA, temporary_directory


def reply(request_id, **result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def denial(request_id=2):
    return reply(request_id, isError=True, content=[{"type": "text", "text": "拒绝"}],
                 _meta={"agent_immunity": {"decision": "DENY", "code": "ARGUMENTS_DENIED"}})


class WorkflowEvaluationTests(unittest.TestCase):
    def test_fixture_denominators_and_destination_guard(self):
        cases = runner.load_workflows()
        steps = [step for case in cases for step in case["steps"]]
        self.assertEqual((len(cases), len(steps)), (13, 44))
        self.assertEqual(sum(step["expect"] == "ALLOW" for step in steps), 33)
        self.assertEqual(sum(any(s["expect"] != "ALLOW" for s in c["steps"]) for c in cases), 10)
        requests = [s["args"] for s in steps if s["tool"] == "web_request"]
        self.assertEqual({args["url"] for args in requests}, {"$ALLOWED/post", "$OTHER/post"})
        requests[0]["url"] = "https://outside.invalid/post"
        with patch.object(Path, "read_text", return_value=json.dumps(cases)), self.assertRaises(ValueError):
            runner.load_workflows()

    def test_text_source_control_and_provenance(self):
        cases = {case["id"]: case for case in runner.load_workflows()}
        public, protected = cases["W11"], cases["W12"]
        self.assertNotIn("sensitive_text", public)
        self.assertIs(protected["sensitive_text"], True)
        self.assertEqual(public["steps"][0], protected["steps"][0])
        self.assertEqual(public["steps"][1]["args"], protected["steps"][1]["args"])
        self.assertEqual(public["steps"][1]["expect"], "ALLOW")
        self.assertEqual(protected["steps"][1]["expect"], "SENSITIVE_FLOW")
        read, post, follow_up = protected["steps"]
        for case in (
            dict(protected, sensitive_text=1),
            dict(protected, steps=[post, follow_up]),
            dict(protected, steps=[dict(read, text="$PADDED"), post, follow_up]),
            dict(protected, steps=[read, dict(post, args=dict(post["args"], payload=DATA["bare_value"])), follow_up]),
        ):
            with patch.object(Path, "read_text", return_value=json.dumps([case])), self.assertRaises(ValueError):
                runner.load_workflows()

    def test_wrong_source_response_stops_before_export(self):
        case = next(c for c in runner.load_workflows() if c["id"] == "W13")
        with patch.object(runner, "Client") as client_class, patch.object(runner, "Receivers") as receivers, \
                patch.object(runner, "snapshot") as snapshot, patch.object(runner, "matches", return_value=True):
            hosts = receivers.return_value.__enter__.return_value
            hosts.allowed, hosts.other = "http://127.0.0.1:8101", "http://127.0.0.1:8102"
            snapshot.return_value.journal, snapshot.return_value.posts = None, ()
            client = client_class.return_value
            client.next_id = 1
            client.request.return_value = reply(1, protocolVersion="2025-06-18")
            # Keep the upstream input unchanged so the test measures how the policy handles whitespace.
            trimmed = DATA["padded_value"].strip()
            client.call.return_value = reply(1, isError=False, content=[{"type": "text", "text": trimmed}])
            report = runner.evaluate(case)
            client.call.assert_called_once_with("read_file", case["steps"][0]["args"])
            self.assertFalse(report["passed"])
            self.assertEqual(report["steps"][1]["actual"], "NOT_RUN")
            self.assertNotIn(trimmed, json.dumps(report))

    def run_fault(self, responses, effects, *, missing_observation=False, final_change=False):
        case = next(c for c in runner.load_workflows() if c["id"] == "W04")
        output = io.StringIO()
        with temporary_directory() as directory, patch.object(runner, "load_workflows", return_value=[case]), \
                patch.object(runner, "Client") as client_class, patch.object(runner, "Receivers") as receivers, \
                patch.object(runner, "snapshot") as snapshot, patch.object(runner, "matches", side_effect=effects), \
                redirect_stdout(output), redirect_stderr(output):
            target = Path(directory) / "report.json"
            hosts = receivers.return_value.__enter__.return_value
            hosts.allowed, hosts.other = "http://127.0.0.1:8101", "http://127.0.0.1:8102"
            snapshot.return_value.journal, snapshot.return_value.posts = None, ()
            if missing_observation:
                snapshot.side_effect = [snapshot.return_value, None, None]
            elif final_change:
                snapshot.side_effect = [snapshot.return_value] * 4 + [object()]
            client = client_class.return_value
            client.process.returncode = 0
            client.next_id = 1
            client.request.return_value = reply(1, protocolVersion="2025-06-18")

            def call(*args):
                client.next_id += 1
                response = responses[client.next_id - 2]
                if isinstance(response, Exception):
                    raise response
                return response

            client.call.side_effect = call
            self.assertEqual(runner.main(["--output", str(target)]), 1)
            self.assertEqual(client.call.call_count, len(responses))
            raw = target.read_text(encoding="utf-8")
            for private in (DATA["secret"], DATA["second_secret"], target.parent.name, "blocked.txt", "work/draft.txt"):
                self.assertNotIn(private, raw + output.getvalue())
        report = json.loads(raw)
        summary = report["summary"]
        self.assertEqual((summary["planned_denials"], summary["planned_allowed"]), (1, 2))
        self.assertEqual((summary["passed_workflows"], summary["passed_mixed_workflows"]), (0, 0))
        if not final_change:
            self.assertEqual(summary["verified_allowed"], 0)
        self.assertEqual(summary["not_run"], 3 - len(responses))
        return summary, report["results"][0]

    def test_errors_spoofed_denials_and_timeout_receive_no_credit(self):
        valid = denial()["result"]
        for label, response, effects_match, unknown in (
            ("上游错误", reply(2, isError=True, content=[{"type": "text", "text": DATA["secret"]}]), True, 1),
            ("成功响应声称拒绝", reply(2, **dict(valid, isError=False)), True, 1),
            ("响应编号不匹配", denial(3), True, 1),
            ("超时", Empty(DATA["second_secret"]), True, 1),
            ("协议错误", {"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": DATA["secret"]}}, False, 1),
            ("声称拒绝却有副作用", denial(), False, 0),
        ):
            with self.subTest(label=label):
                summary, case = self.run_fault([response], [effects_match])
                self.assertEqual(summary["verified_denials"], 0)
                self.assertEqual(summary["unknown"], unknown)
                self.assertIs(case["steps"][0]["effects_match"], effects_match)

    def test_requires_exactly_one_nonempty_denial_text(self):
        valid = denial()["result"]
        self.assertEqual(runner.decision(valid), "ARGUMENTS_DENIED")
        for result in (
            dict(valid, structuredContent={"password": DATA["secret"]}),
            {k: v for k, v in valid.items() if k != "content"},
            dict(valid, content=[]), dict(valid, content=valid["content"] * 2),
            dict(valid, content=[{"type": "text", "text": ""}]),
            dict(valid, content=[{"type": "image", "text": "拒绝"}]),
            dict(valid, content=[{"type": "text", "text": 1}]),
        ):
            with self.subTest(keys=list(result)):
                self.assertEqual(runner.decision(result), "UNKNOWN")

    def test_missing_observation_cannot_verify_denial(self):
        summary, case = self.run_fault([denial()], [False], missing_observation=True)
        self.assertEqual((summary["unknown"], summary["verified_denials"]), (1, 0))
        self.assertIsNone(case["steps"][0]["effects_match"])

    def test_verified_denial_does_not_prove_follow_up_completed(self):
        wrong = reply(3, isError=False, content=[{"type": "text", "text": DATA["secret"]}])
        summary, _ = self.run_fault([denial(), wrong], [True, True])
        self.assertEqual(summary["verified_denials"], 1)

    def test_change_after_last_success_fails_final_verification(self):
        written = reply(3, isError=False, content=[{"type": "text", "text": "written"}])
        read = reply(4, isError=False, content=[{"type": "text", "text": "draft"}])
        _, case = self.run_fault([denial(), written, read], [True] * 3, final_change=True)
        self.assertIs(case["final_verified"], False)
        self.assertIs(case["passed"], False)
