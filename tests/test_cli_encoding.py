"""Check both operator languages on western pipes and keep embedded/protocol streams intact."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from agent_immunity import cli, drill
from agent_immunity._cli_encoding import configure_cli_output
from agent_immunity._cli_language import msg
from agent_immunity.demo import StdioSession
from tests.support import temporary_directory


class CliEncodingTests(unittest.TestCase):
    def run_cli(self, module, *arguments):
        return subprocess.run(
            [sys.executable, "-B", "-m", "agent_immunity." + module, *arguments],
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1252"),
            capture_output=True, timeout=30, check=False,
        )

    def test_help_is_utf8_in_a_western_pipe(self):
        for module, args in (
            ("cli", []), ("cli", ["demo"]), ("cli", ["proxy"]), ("cli", ["upgrade"]),
            ("demo", []), ("doctor", []), ("capture", []), ("probe", []), ("drill", []), ("mcp_stdio", []),
        ):
            for lang in ([], ["--lang", "zh"]):
                with self.subTest(module=module, args=args, lang=lang):
                    result = self.run_cli(module, *lang, *args, "--help")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    output = result.stdout.decode("utf-8")
                    self.assertIn("--lang", output)
                    if lang:
                        self.assertRegex(output, r"[\u4e00-\u9fff]")
                    else:
                        self.assertNotRegex(output, r"[\u4e00-\u9fff]")

    def test_drill_text_and_proxy_error_are_readable(self):
        result = self.run_cli("drill", "--policy", "examples/readonly.json",
                              "--old-catalog", "examples/catalog.json", "--new-catalog", "examples/catalog.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Upgrade comparison", result.stdout.decode("utf-8"))
        result = self.run_cli("cli", "proxy", "--policy", "missing.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn("an upstream command is required", result.stderr.decode("utf-8"))
        localized = self.run_cli("cli", "--lang", "zh", "proxy", "--policy", "missing.json")
        self.assertEqual(localized.returncode, 2)
        self.assertEqual(localized.stdout, b"")
        self.assertIn("需要上游命令", localized.stderr.decode("utf-8"))

    def test_doctor_error_is_readable(self):
        result = self.run_cli("doctor", "--policy", "missing.json", "--tool", "name")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn("Tool visibility requires", result.stderr.decode("utf-8"))

    def test_proxy_does_not_reconfigure_protocol_stdout(self):
        with (
            io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as out,
            patch.object(sys, "__stdout__", out),
            patch.object(sys, "stdout", out),
            patch.object(sys, "argv", ["proxy", "--policy", "p", "--", "other", "--help"]),
            patch.object(sys, "stderr", io.StringIO()),
        ):
            configure_cli_output(None, protocol=True)
            self.assertEqual(out.encoding, "cp1252")

    def test_nested_language_is_restored_even_after_help_exits(self):
        with patch.object(sys, "stdout", io.StringIO()) as output:
            with self.assertRaises(SystemExit) as stopped:
                cli.main(["--lang", "zh", "upgrade", "--help"])
            self.assertEqual(stopped.exception.code, 0)
            self.assertRegex(output.getvalue(), r"[\u4e00-\u9fff]")
        self.assertEqual(msg("English", "中文"), "中文")
        with patch.object(sys, "stdout", io.StringIO()) as output:
            self.assertEqual(cli.main(["--help"]), 0)
            self.assertIn("commands:", output.getvalue())
            self.assertNotIn("命令", output.getvalue())

    def test_invalid_language_fails_before_dispatch(self):
        for module, args, code in (("cli", [], 2), ("drill", [], 1), ("cli", ["upgrade"], 1)):
            with self.subTest(module=module, args=args):
                result = self.run_cli(module, *args, "--lang", "unused-private-value", "--help")
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"--lang", result.stderr)
                self.assertNotIn(b"unused-private-value", result.stderr)

    def test_terminal_language_preserves_protocol_denials_and_upstream_text(self):
        repo = Path(__file__).resolve().parents[1]
        body = "Quarterly report · 季度报告\n"
        with temporary_directory() as directory:
            root = Path(directory)
            (root / "note.txt").write_bytes(body.encode("utf-8"))
            policy = json.loads((repo / "examples/readonly.json").read_bytes())
            policy["workspace"] = "."
            policy_path = root / "policy.json"
            policy_path.write_text(json.dumps(policy), encoding="utf-8")
            replies = []
            for prefix in ([], ["--lang", "zh"]):
                client = StdioSession([sys.executable, "-B", "-m", "agent_immunity.cli", *prefix, "proxy",
                                       "--policy", str(policy_path), "--", sys.executable, "-I", "-B",
                                       str(repo / "examples/local_tools.py")], 10, cwd=repo)
                try:
                    client.handshake()
                    self.assertEqual(client.tools(), ["read_file"])
                    read = client.call("read_file", {"path": "note.txt"})["result"]
                    self.assertEqual(read["content"], [{"type": "text", "text": body}])
                    denied = client.call("unregistered", {})["result"]
                    self.assertEqual(denied, {
                        "isError": True,
                        "content": [{"type": "text", "text":
                                     "Tool not registered in the local policy. The call was not forwarded."}],
                        "_meta": {"agent_immunity": {"decision": "DENY", "code": "UNKNOWN_TOOL"}},
                    })
                    invalid = client.call("read_file", {})["result"]
                    self.assertEqual(invalid, {
                        "isError": True,
                        "content": [{"type": "text", "text": "The arguments failed a type, size, path, destination "
                                     "or execution allowlist check. The call was not forwarded."}],
                        "_meta": {"agent_immunity": {"decision": "DENY", "code": "ARGUMENTS_DENIED"}},
                    })
                    explained = self.run_cli("cli", *prefix, "explain", "ARGUMENTS_DENIED")
                    self.assertEqual(explained.returncode, 0)
                    self.assertEqual(explained.stderr, b"")
                    self.assertIn("白名单" if prefix else "allowlist", explained.stdout.decode("utf-8"))
                    replies.append((denied, invalid))
                finally:
                    self.assertEqual(client.close(), 0)
            self.assertEqual(replies[0], replies[1])

    def test_explicit_argv_and_replaced_streams_keep_their_encoding(self):
        with (
            io.TextIOWrapper(io.BytesIO(), encoding="gb18030") as out,
            patch.object(sys, "stdout", out),
        ):
            configure_cli_output(None)
            self.assertEqual(out.encoding, "gb18030")
            with patch.object(sys, "__stdout__", out):
                self.assertEqual(cli.main(["--help"]), 0)
                with self.assertRaises(SystemExit) as stopped:
                    drill.main(["--help"])
                self.assertEqual(stopped.exception.code, 0)
                self.assertEqual(out.encoding, "gb18030")
