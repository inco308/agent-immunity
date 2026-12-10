"""真实入口在西文重定向环境使用 UTF-8，嵌入调用与协议通道保持原样。"""
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from agent_immunity import cli, drill
from agent_immunity._cli_encoding import configure_cli_output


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
            with self.subTest(module=module, args=args):
                result = self.run_cli(module, *args, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(result.stdout.decode("utf-8"), r"[\u4e00-\u9fff]")

    def test_drill_text_and_proxy_error_are_readable(self):
        result = self.run_cli("drill", "--policy", "examples/readonly.json",
                              "--old-catalog", "examples/catalog.json", "--new-catalog", "examples/catalog.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("升级漂移演练", result.stdout.decode("utf-8"))
        result = self.run_cli("cli", "proxy", "--policy", "missing.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn("需要上游命令", result.stderr.decode("utf-8"))

    def test_doctor_error_is_readable(self):
        result = self.run_cli("doctor", "--policy", "missing.json", "--tool", "name")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn("查询工具可见性需要", result.stderr.decode("utf-8"))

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
