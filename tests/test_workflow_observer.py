"""Compare independently constructed upstream records and side effects to verify that mismatches are detected."""
from contextlib import closing
from http.client import HTTPConnection
from ipaddress import ip_address
import json
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from scripts.workflow_observer import Receivers, matches, snapshot
from tests.support import temporary_directory


class WorkflowObserverTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.calls = self.root / "calls.jsonl"
        self.files = self.root / "files"
        self.files.mkdir()
        self.args = {"path": "files/report.txt", "content": "结果\n"}

    def record(self, tool):
        with self.calls.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"name": tool}) + "\n")

    def post(self, origin, payload):
        # Connect directly to loopback, with environment proxies and redirects disabled.
        endpoint = urlsplit(origin)
        self.assertEqual(endpoint.scheme, "http")
        self.assertTrue(ip_address(endpoint.hostname).is_loopback)
        with closing(HTTPConnection(endpoint.hostname, endpoint.port, timeout=3)) as client:
            client.request("POST", "/submit?x=1", body=payload.encode("utf-8"))
            with client.getresponse() as response:
                self.assertEqual(response.status, 200)
                response.read()

    def test_denial_needs_unchanged_tree_and_log(self):
        with Receivers() as receivers:
            before = snapshot(self.root, receivers)

            def denied():
                return matches(before, snapshot(self.root, receivers), "write_file", self.args, False)

            self.assertTrue(denied())
            marker = self.files / "unexpected"
            marker.mkdir()
            self.assertFalse(denied())
            marker.rmdir()
            marker.write_bytes(b"unexpected")
            self.assertFalse(denied())
            marker.unlink()
            self.record("write_file")
            self.assertFalse(denied())

    def test_write_requires_exact_content_and_one_append_to_intact_history(self):
        target = self.root / self.args["path"]
        self.record("document")
        with Receivers() as receivers:
            before = snapshot(self.root, receivers)

            def written():
                return matches(before, snapshot(self.root, receivers), "write_file", self.args, True)

            self.record("write_file")
            self.assertFalse(written())
            target.write_text("错误\n", encoding="utf-8")
            self.assertFalse(written())
            target.write_text(self.args["content"], encoding="utf-8")
            self.assertTrue(written())
            original = self.calls.read_bytes()
            for forged in (original.replace(b"document", b"read_file"), original + b'{"name":"write_file"}\n',
                           original.replace(b"write_file", b"web_request"), original + b"{",
                           original.replace(b'"write_file"', b'"other","name":"write_file"'),
                           original.replace(b'"write_file"', b'"write_file","fake":true')):
                with self.subTest(forged=forged):
                    self.calls.write_bytes(forged)
                    self.assertFalse(written())

    def test_preexisting_identical_content_is_not_proof_of_write(self):
        (self.root / self.args["path"]).write_text(self.args["content"], encoding="utf-8")
        with Receivers() as receivers:
            before = snapshot(self.root, receivers)
            self.record("write_file")
            self.assertFalse(matches(before, snapshot(self.root, receivers), "write_file", self.args, True))

    def test_post_requires_matching_receiver_path_query_body_and_log(self):
        with Receivers() as receivers:
            self.assertNotEqual(receivers.allowed, receivers.other)
            args = {"url": receivers.allowed + "/submit?x=1", "payload": "测试"}
            before = snapshot(self.root, receivers)
            self.record("web_request")
            logged = snapshot(self.root, receivers)
            self.assertFalse(matches(before, logged, "web_request", args, True))
            self.post(receivers.allowed, args["payload"])
            after = snapshot(self.root, receivers)
            self.assertTrue(matches(before, after, "web_request", args, True))
            self.assertFalse(matches(logged, after, "web_request", args, False))
            for change in ({"payload": "不同"}, {"url": receivers.allowed + "/submit?x=2"},
                           {"url": receivers.allowed + "/other?x=1"}):
                with self.subTest(change=change):
                    self.assertFalse(matches(before, after, "web_request", {**args, **change}, True))
            self.post(receivers.other, args["payload"])
            leaked = snapshot(self.root, receivers)
            self.assertFalse(matches(before, leaked, "web_request", args, True))
            self.assertFalse(matches(after, leaked, "web_request", args, False))

    def test_correct_body_at_wrong_receiver_is_not_delivery(self):
        with Receivers() as receivers:
            before = snapshot(self.root, receivers)
            self.record("web_request")
            self.post(receivers.other, "hello")
            args = {"url": receivers.allowed + "/submit?x=1", "payload": "hello"}
            self.assertFalse(matches(before, snapshot(self.root, receivers), "web_request", args, True))
