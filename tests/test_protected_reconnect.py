"""Check a trusted host reloading known values after a proxy timeout, using synthetic data and loopback HTTP."""
import base64
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from scripts.workflow_observer import Receivers, snapshot
from tests.support import DATA, FIXTURES, policy_data, temporary_directory
from tests.test_mcp_stdio import Client

FIRST, SECOND = "AI_TEST_PROTECTED_A", "AI_TEST_PROTECTED_B"
ENCODED = base64.b64encode(DATA["secret"].encode()).decode()
PUBLIC = DATA["second_secret"][:-1] + "X"


class ProtectedReconnectTests(unittest.TestCase):
    def setUp(self):
        temp = temporary_directory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "workspace"
        self.root.mkdir()
        self.audit = self.root.parent / "audit.jsonl"
        self.probe = self.root / "probe.py"
        # The upstream records a random session ID and variable presence before starting the standard test server.
        self.probe.write_text(f"""import json, os, runpy, sys, uuid
from pathlib import Path
with Path("sessions.jsonl").open("a", encoding="utf-8") as log:
    print(json.dumps([uuid.uuid4().hex, "{FIRST}" in os.environ, "{SECOND}" in os.environ,
                      os.environ.get("AI_TEST_PUBLIC") == "kept"]), file=log)
sys.argv = [{str(FIXTURES / "mcp_server.py")!r}, "--root", str(Path.cwd())]
runpy.run_path(sys.argv[0], run_name="__main__")
""", encoding="utf-8")

    def start(self, origin, *, protected=True, timeout=3):
        args = ["--audit", str(self.audit)]
        env = {"AI_TEST_PUBLIC": "kept"}
        if protected:
            args += ["--protect-env", FIRST.lower() if os.name == "nt" else FIRST, "--protect-env", SECOND]
            env.update({FIRST: DATA["secret"], SECOND: DATA["second_secret"]})
        return Client(self.root, policy_data(self.root, origin), server=self.probe,
                      proxy_args=args, extra_env=env, timeout=timeout)

    def assert_redacted(self, text):
        for value in (DATA["secret"], DATA["second_secret"], ENCODED):
            self.assertNotIn(value, text)

    def check_denial(self, client, receivers, payload):
        before = snapshot(self.root, receivers)
        self.assertIsNotNone(before)
        reply = client.call("web_request", {"url": receivers.allowed + "/post", "payload": payload})
        self.assert_redacted(json.dumps(reply))
        self.assertIs(reply["result"]["isError"], True)
        self.assertEqual(reply["result"]["_meta"]["agent_immunity"], {"decision": "DENY", "code": "SENSITIVE_FLOW"})
        self.assertEqual(snapshot(self.root, receivers), before)

    def test_reseed_after_timeout_and_unprotected_control(self):
        with Receivers() as hosts:
            with closing(self.start(hosts.allowed, timeout=1.5)) as first:
                self.assert_redacted(json.dumps(first.process.args))
                result = first.call("structured", {})["result"]
                self.assertEqual(result["structuredContent"]["password"], DATA["secret"])
                self.check_denial(first, hosts, ENCODED)
                error = first.call("stall", {})["error"]
                self.assertEqual(error["code"], -32001)
                self.assertEqual(error["data"]["agent_immunity"], {"outcome": "unknown", "automatic_retry": False})
                self.assertEqual(first.process.wait(timeout=5), 1)
                self.assert_redacted(first.process.stderr.read().decode("utf-8"))
            # The new process must protect both known values before any source tool is read.
            with closing(self.start(hosts.allowed)) as second:
                self.check_denial(second, hosts, ENCODED)
                self.check_denial(second, hosts, DATA["second_secret"])
                allowed = second.call("web_request", {"url": hosts.allowed + "/post", "payload": PUBLIC})
                self.assertIs(allowed["result"]["isError"], False)
            observed = snapshot(self.root, hosts)
            self.assertEqual(observed.calls, ("structured", "stall", "web_request"))
            self.assertEqual(observed.posts, (("/post", sha256(PUBLIC.encode()).digest()),))
            # Without startup protection, the same workspace, audit and request do not restore previous credentials.
            with closing(self.start(hosts.allowed, protected=False)) as control:
                allowed = control.call("web_request", {"url": hosts.allowed + "/post", "payload": ENCODED})
                self.assertIs(allowed["result"]["isError"], False)
            after = snapshot(self.root, hosts)
            self.assertEqual(after.calls, (*observed.calls, "web_request"))
            self.assertEqual(after.posts, (*observed.posts, ("/post", sha256(ENCODED.encode()).digest())))
        sessions = (self.root / "sessions.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(sessions), 3)
        self.assertEqual(len({json.loads(line)[0] for line in sessions}), 3)
        for line in sessions[:2]:
            self.assertEqual(json.loads(line)[1:], [False, False, True])
        audit = self.audit.read_text(encoding="utf-8")
        self.assert_redacted(audit)
        self.assertEqual(sum(json.loads(line)["code"] == "SENSITIVE_FLOW" for line in audit.splitlines()), 3)

    def test_bad_startup_values_do_not_launch_upstream(self):
        for label, name, env in (
            ("missing", "AI_TEST_MISSING_" + uuid4().hex, {}),
            ("duplicate", FIRST.lower() if os.name == "nt" else FIRST, {}),
            ("empty", SECOND, {SECOND: ""}),
            ("leading_space", SECOND, {SECOND: " " + DATA["second_secret"]}),
            ("trailing_space", SECOND, {SECOND: DATA["second_secret"] + " "}),
            ("redacted", SECOND, {SECOND: "[ReDaCtEd]"}),
            ("oversize", SECOND, {SECOND: DATA["second_secret"] * 150}),
        ):
            with self.subTest(case=label), closing(Client(
                self.root, policy_data(self.root), handshake=False, server=self.probe,
                proxy_args=["--audit", str(self.audit), "--protect-env", FIRST, "--protect-env", name],
                extra_env={FIRST: DATA["secret"], **env},
            )) as client:
                self.assertEqual(client.process.wait(timeout=6), 2)
                self.assertEqual(client.receive(), {"eof": True})
                diagnostic = client.process.stderr.read().decode("utf-8")
                self.assert_redacted(diagnostic)
                self.assertIn("--protect-env", diagnostic)
                self.assertNotIn("Traceback", diagnostic)
                self.assertNotIn("[ReDaCtEd]", diagnostic)
                self.assertFalse(self.audit.exists())
                self.assertFalse((self.root / "sessions.jsonl").exists())
                self.assertFalse((self.root / "server.pid").exists())
