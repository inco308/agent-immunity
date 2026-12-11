"""Verify redacted CLI diagnostics for missing, inaccessible and invalid input files."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import doctor, scaffold
from tests.support import temporary_directory


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POLICY = EXAMPLES / "readonly.json"
CATALOG = EXAMPLES / "catalog.json"


class InputDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "private-input"

    def check_error(self, option, path, expected, lang=()):
        args = ["--policy", str(POLICY)] if option != "--policy" else []
        output = StringIO()
        with redirect_stdout(output):
            code = doctor.main([*lang, *args, option, str(path), "--json"])
        self.assertEqual(code, 1)
        self.assertNotIn(self.private.name, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "error")
        self.assertIsNone(report["hidden_tools"])
        issue, = report["findings"]
        self.assertEqual(issue["code"], "CATALOG_INVALID" if option == "--catalog" else "POLICY_INVALID")
        if option == "--baseline":
            self.assertEqual(issue["policy_role"], "baseline")
            self.assertEqual(report["comparison"]["status"], "not_compared")
        self.assertIn(option, issue["message"])
        self.assertIn(expected, issue["message"])
        if option == "--catalog":
            draft = self.root / "draft.json"
            errors = StringIO()
            with redirect_stderr(errors):
                code = scaffold.main([*lang, "--catalog", str(path), "--output", str(draft)])
            self.assertEqual(code, 1)
            self.assertFalse(draft.exists())
            self.assertEqual(errors.getvalue().strip(), issue["message"])

    def test_missing_file_and_directory(self):
        directory = self.private / "folder"
        directory.mkdir(parents=True)
        for path, en, zh in ((self.private / "absent", "File not found", "文件不存在"),
                             (directory, "points to a directory", "指向目录")):
            for option in ("--policy", "--baseline", "--catalog"):
                for lang, expected in (((), en), (("--lang", "zh"), zh)):
                    with self.subTest(option=option, language=lang, expected=expected):
                        self.check_error(option, path, expected, lang)

    def test_permission_error(self):
        original = Path.open
        self.private.touch()

        def deny_selected(source, *args, **kwargs):
            if source == self.private:
                raise PermissionError(self.private.name)
            return original(source, *args, **kwargs)

        for option in ("--policy", "--baseline", "--catalog"):
            with self.subTest(option=option), patch.object(Path, "open", deny_selected):
                self.check_error(option, self.private, "Permission denied")

    def test_broken_json_keeps_format_diagnostic(self):
        self.private.write_text("{", encoding="utf-8")
        for report in (doctor.check(self.private), doctor.check(POLICY, self.private)):
            self.assertIn("UTF-8", report["findings"][0]["message"])
            self.assertNotIn(self.private.name, str(report))

    def test_text_only_reports_known_hidden_count(self):
        for policy, catalog, expected in ((POLICY, CATALOG, 2), (EXAMPLES / "policy.json", CATALOG, 0),
                                          (POLICY, None, None), (POLICY, self.private, None)):
            args = ["--policy", str(policy)]
            if catalog:
                args.extend(["--catalog", str(catalog)])
            output = StringIO()
            with self.subTest(args=args), redirect_stdout(output):
                doctor.main(args)
                if expected is None:
                    self.assertNotIn("hidden tools", output.getvalue())
                else:
                    self.assertIn(f"hidden tools {expected}", output.getvalue())
