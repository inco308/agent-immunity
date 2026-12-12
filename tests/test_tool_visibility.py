"""Check tool discovery by name offline without masking the underlying policy check result."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agent_immunity import doctor
from tests.support import temporary_directory


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POLICY = EXAMPLES / "readonly.json"
CATALOG = EXAMPLES / "catalog.json"


class ToolVisibilityTests(unittest.TestCase):
    def invoke(self, *options):
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = doctor.main(["--policy", str(POLICY), "--catalog", str(CATALOG), *options])
        return code, stdout.getvalue()

    def test_query_is_optional_and_does_not_reread_catalog(self):
        normal = doctor.check(POLICY, CATALOG)
        self.assertNotIn("tool_visibility", normal)
        self.assertEqual(normal["status"], "pass")
        with patch.object(doctor, "read_catalog", wraps=doctor.read_catalog) as load:
            code, text = self.invoke("--tool", "read_file", "--json")
            load.assert_called_once_with(CATALOG)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text), dict(normal, tool_visibility="visible"))

    def test_hidden_and_unknown_names_do_not_pass_or_echo_user_input(self):
        for name, state, issue in (("write_file", "hidden", "TOOL_HIDDEN"),
                                   ("READ_FILE", "missing", "TOOL_NOT_LISTED")):
            with self.subTest(state=state):
                code, text = self.invoke("--tool", name)
                self.assertEqual(code, 1)
                self.assertIn(state, text)
                self.assertIn(issue, text)
                self.assertNotIn(name, text)
                self.assertNotIn(str(EXAMPLES), text)

    def test_invalid_snapshot_or_policy_cannot_establish_visibility(self):
        for policy, catalog, code in ((POLICY, POLICY, "CATALOG_INVALID"), (CATALOG, CATALOG, "POLICY_INVALID")):
            with self.subTest(code=code):
                report = doctor.check(policy, catalog, tool="write_file")
                self.assertEqual(report["tool_visibility"], "unknown")
                self.assertEqual(report["status"], "error")
                self.assertEqual([row["code"] for row in report["findings"]], [code])

    def test_missing_registered_tool_is_reported_once(self):
        with temporary_directory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text('{"tools":[]}', encoding="utf-8")
            report = doctor.check(POLICY, path, tool="read_file")
        self.assertEqual(report["tool_visibility"], "missing")
        self.assertEqual(report["status"], "error")
        self.assertEqual([row["code"] for row in report["findings"]], ["TOOL_MISSING"])

    def test_name_match_preserves_contract_review_and_errors(self):
        for schema, status in (({"type": "string", "minLength": 1}, "review"), ({"type": "integer"}, "error")):
            with self.subTest(status=status), temporary_directory() as directory:
                path = Path(directory) / "catalog.json"
                catalog = json.loads(CATALOG.read_bytes())
                catalog["tools"][0]["description"] = "private-description"
                catalog["tools"][0]["inputSchema"]["properties"]["path"] = schema
                path.write_text(json.dumps(catalog), encoding="utf-8")
                report = doctor.check(POLICY, path, tool="read_file")
                self.assertEqual(report["tool_visibility"], "visible")
                self.assertEqual(report["status"], status)
                self.assertNotIn("private-description", json.dumps(report))

    def test_query_requires_catalog_and_nonblank_name(self):
        for args in (["--tool", "read_file"], ["--catalog", str(CATALOG), "--tool", "  "]):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                doctor.main(["--policy", str(POLICY), *args])
            self.assertEqual(error.exception.code, 2)
