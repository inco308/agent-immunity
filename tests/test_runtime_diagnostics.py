"""Identify process failures without leaking upstream data or polluting protocol output."""
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from agent_immunity.mcp_stdio import StdioProxy
from tests.support import policy, policy_data, temporary_directory
from tests.test_mcp_stdio import Client, REPO

MARKER = "private-runtime-test-marker"


class RuntimeDiagnosticsTests(unittest.TestCase):
    def run_without_request(self, *command, language="en"):
        proxy = [sys.executable, "-X", "utf8", "-m", "agent_immunity.cli", "proxy",
                 "--lang", language, "--policy", "examples/readonly.json", "--", *command]
        with subprocess.Popen(proxy, cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            # Keep stdin open so the proxy cannot exit normally on client EOF.
            try:
                self.assertEqual(process.wait(timeout=10), 1)
            finally:
                if process.poll() is None:
                    process.kill()
                stdout, stderr = process.communicate(timeout=5)
        self.assertEqual(stdout, b"")
        diagnostic = stderr.decode("utf-8")
        self.assertEqual(len(diagnostic.splitlines()), 1)
        self.assertNotIn(MARKER, diagnostic)
        self.assertNotIn(str(REPO), diagnostic)
        return diagnostic

    def test_program_not_found(self):
        diagnostic = self.run_without_request(str(REPO / (MARKER + ".exe")), MARKER)
        self.assertIn("UPSTREAM_NOT_FOUND", diagnostic)

    def test_exit_before_any_request(self):
        for language, hint in (("en", "initialization"), ("zh", "初始化")):
            with self.subTest(language=language):
                diagnostic = self.run_without_request(sys.executable, "-c", f"import sys; sys.stderr.write('{MARKER}')",
                                                      language=language)
                self.assertIn("-32003", diagnostic)
                self.assertIn(hint, diagnostic)

    def test_client_output_failure_precedes_upstream_start(self):
        with temporary_directory() as root:
            proxy = StdioProxy(policy(Path(root)), [MARKER], input_stream=io.BytesIO())
            with patch("agent_immunity.client_output.os.dup", side_effect=OSError(MARKER)), \
                    patch("subprocess.Popen") as start:
                self.assertEqual(proxy.run(), 1)
                start.assert_not_called()
            self.assertIn("CLIENT_OUTPUT_INIT_FAILED", proxy.diagnostic)
            self.assertNotIn(MARKER, proxy.diagnostic)

    def test_startup_error_classification(self):
        with temporary_directory() as root:
            for error, code in ((PermissionError, "UPSTREAM_ACCESS_DENIED"), (OSError, "UPSTREAM_START_FAILED")):
                proxy = StdioProxy(policy(Path(root)), [MARKER], input_stream=io.BytesIO(), output_stream=io.BytesIO())
                with self.subTest(code=code), patch("subprocess.Popen", side_effect=error(MARKER)):
                    self.assertEqual(proxy.run(), 1)
                    self.assertIn(code, proxy.diagnostic)
                    self.assertNotIn(MARKER, proxy.diagnostic)

    def test_handshake_failure_goes_only_to_request(self):
        with temporary_directory() as directory:
            root = Path(directory)
            responses = []
            for language in ("en", "zh"):
                with self.subTest(language=language):
                    client = Client(root, policy_data(root), mode="invalid_initialize", handshake=False, language=language)
                    try:
                        result = client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                               "clientInfo": {"name": MARKER, "version": "1"}})
                        self.assertEqual(result["error"]["code"], -32603)
                        self.assertIn("2025-06-18", result["error"]["message"])
                        self.assertIn("handshake", result["error"]["message"].lower())
                        self.assertNotIn(MARKER, str(result))
                        self.assertNotIn("data", result["error"])
                        self.assertEqual(client.process.wait(timeout=5), 1)
                        self.assertEqual(client.receive(), {"eof": True})
                        self.assertEqual(client.process.stderr.read(), b"")
                        responses.append(result)
                    finally:
                        client.close()
            self.assertEqual(len(responses), 2)
            self.assertEqual(*responses)
