"""Generate client configuration only after a successful offline policy check."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_immunity.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POLICY = EXAMPLES / "readonly.json"
CATALOG = EXAMPLES / "catalog.json"
MARKER = "private-argument-for-test"


class ClientConfigTests(unittest.TestCase):
    def invoke(self, *args, catalog=CATALOG, expected=0, language=None):
        stdout, stderr = StringIO(), StringIO()
        policy = os.path.relpath(POLICY) if Path.cwd().drive == POLICY.drive else str(POLICY)
        with redirect_stdout(stdout), redirect_stderr(stderr), \
                patch("subprocess.Popen", side_effect=AssertionError("Offline configuration must not start a subprocess")):
            try:
                lang = ["--lang", language] if language else []
                code = main(["config", *lang, "--policy", policy, "--catalog", str(catalog), *args])
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, expected, stderr.getvalue())
        self.assertNotIn(MARKER, stderr.getvalue())
        if expected:
            self.assertEqual(stdout.getvalue(), "")
            self.assertTrue(stderr.getvalue().strip())
            return stderr.getvalue()
        return json.loads(stdout.getvalue())

    def test_preserve_upstream_arguments_and_only_forward_variable_names(self):
        options = ["--protect-env", "TOKEN_ONE", "--protect-env", "TOKEN_TWO"]
        upstream = [sys.executable, "../测试 目录/server.py", "--policy", "other.json", "--lang", "zh", "--", ""]
        with patch.dict(os.environ, {"TOKEN_ONE": MARKER}):
            os.environ.pop("TOKEN_TWO", None)
            result = self.invoke(*options, "--", *upstream)
            self.assertEqual(self.invoke(*options, "--", *upstream, language="zh"), result)
        self.assertEqual(result, {
            "command": sys.executable,
            "args": ["-I", "-X", "utf8", "-m", "agent_immunity.mcp_stdio",
                     "--policy", str(POLICY), *options, "--", *upstream],
        })

    def test_invalid_environment_name_reports_the_same_error_in_each_language(self):
        for language, fragment in ((None, "distinct environment variable names"), ("zh", "环境变量名")):
            with self.subTest(language=language):
                error = self.invoke("--protect-env", "bad-name", "--", sys.executable, expected=2, language=language)
                self.assertIn(fragment, error)

    def test_invalid_launch_options(self):
        for args in ([], ["--"], [sys.executable, MARKER], ["--", "python", MARKER],
                     ["--", str(POLICY), MARKER], ["--", str(EXAMPLES), MARKER], ["--", str(EXAMPLES / "missing-program"), MARKER],
                     ["--protect-env", "bad-name", "--", sys.executable, MARKER],
                     ["--protect-env", "NAME", "--protect-env", "NAME", "--", sys.executable, MARKER]):
            with self.subTest(args=args):
                self.invoke(*args, expected=2)

    def test_error_and_review_both_suppress_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            for field, code, issue in (({"type": "integer"}, 1, "TYPE_MISMATCH"),
                                       ({"type": "string", "minLength": 1}, 2, "SCHEMA_REVIEW")):
                with self.subTest(issue=issue):
                    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
                    catalog["tools"][0]["inputSchema"]["properties"]["path"] = field
                    path.write_text(json.dumps(catalog), encoding="utf-8")
                    error = self.invoke("--", sys.executable, MARKER, catalog=path, expected=code)
                    self.assertIn(issue, error)
