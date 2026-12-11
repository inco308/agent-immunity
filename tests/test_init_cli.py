"""Check catalog selection, redacted errors and draft creation through the CLI."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_immunity.cli import main
from tests.support import FIXTURES, temporary_directory


class InitCliTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.catalog = Path(directory.name) / "private-catalog.json"
        self.output = Path(directory.name) / "private-output.json"
        self.catalog.write_bytes((FIXTURES / "upgrade" / "catalog-2026.11.18.json").read_bytes())

    def invoke(self, *tools, output=None, expected=1):
        args = ["init", "--catalog", str(self.catalog), "--output", str(output or self.output)]
        for tool in tools:
            args.extend(["--tool", tool])
        with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            code = main(args)
        self.assertEqual(code, expected)
        self.assertNotIn("private-", stdout.getvalue() + stderr.getvalue())
        if expected:
            self.assertTrue(stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")
        return stderr.getvalue()

    def test_real_catalog_requires_selection_and_produces_stable_bytes(self):
        self.invoke()
        self.assertFalse(self.output.exists())
        self.invoke("get_current_time", "convert_time", expected=0)
        data = self.output.read_bytes()
        tools = json.loads(data)["tools"]
        self.assertEqual(list(tools), ["convert_time", "get_current_time"])
        self.assertEqual(tools["convert_time"]["required"], ["time"])
        self.assertEqual(tools["get_current_time"]["capabilities"], [])
        self.output.unlink()
        self.invoke("convert_time", "get_current_time", expected=0)
        self.assertEqual(self.output.read_bytes(), data)

    def test_redirected_output_can_display_help_and_confirm_creation(self):
        drafts = []
        for options, word in (([], "draft"), (["--lang", "zh"], "草稿")):
            target = self.output.with_suffix(f".{len(drafts)}.json")
            for args in (["--help"], ["--catalog", str(self.catalog), "--tool", "convert_time",
                                      "--output", str(target)]):
                with self.subTest(language=options, args=args):
                    result = subprocess.run([sys.executable, "-m", "agent_immunity.cli", "init", *options, *args],
                                            env=dict(os.environ, PYTHONIOENCODING="cp1252"), capture_output=True,
                                            timeout=20, check=True)
                    self.assertIn(word, result.stdout.decode("utf-8"))
            drafts.append(target.read_bytes())
        self.assertEqual(drafts[0], drafts[1])

    def test_documented_catalog_matches_example_and_reviewed_policy(self):
        from agent_immunity.doctor import check

        repo = Path(__file__).resolve().parents[1]
        examples = repo / "examples"
        catalog = examples / "catalog.json"
        result = subprocess.run([sys.executable, "-I", str(examples / "local_tools.py")],
                                input=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
                                capture_output=True, timeout=20, check=True)
        self.assertEqual(json.loads(result.stdout)["result"], json.loads(catalog.read_bytes()))
        self.catalog = catalog
        self.invoke("read_file", expected=0)
        self.assertEqual(check(self.output, catalog)["status"], "error")
        policy = json.loads(self.output.read_bytes())
        policy["workspace"] = "workspace"
        (self.output.parent / "workspace").mkdir()
        policy["tools"]["read_file"].update(capabilities=["read"], roots=["."], path_fields=["path"])
        for filename in ("init.md", "init_zh.md"):
            with self.subTest(guide=filename):
                guide = (repo / "docs" / filename).read_text(encoding="utf-8")
                self.assertEqual(policy, json.loads(guide.split("```json", 1)[1].split("```", 1)[0]))
        self.output.write_text(json.dumps(policy), encoding="utf-8")
        report = check(self.output, catalog)
        self.assertEqual((report["status"], report["registered_tools"], report["hidden_tools"]), ("pass", 1, 2))

    def test_source_and_existing_output_remain_unchanged(self):
        self.output.write_bytes(b"existing")
        for target in (self.catalog, self.output):
            before = target.read_bytes()
            self.invoke("get_current_time", output=target)
            self.assertEqual(target.read_bytes(), before)
        self.assertEqual(set(self.output.parent.iterdir()), {self.catalog, self.output})

    def test_invalid_catalog_or_selection_leaves_no_draft(self):
        tool = {"name": "private-tool", "inputSchema": {"type": "object"}}
        valid = json.dumps({"tools": [tool]}).encode()
        for data in (b"private-\xff", b'{"tools":[],' + valid[1:],
                     json.dumps({"tools": [tool], "nextCursor": "private-next"}).encode(),
                     json.dumps({"tools": [tool, tool]}).encode(), valid):
            with self.subTest(data=data):
                self.catalog.write_bytes(data)
                self.invoke("private-missing" if data == valid else "private-tool")
                self.assertEqual(list(self.output.parent.iterdir()), [self.catalog])

    def test_oversized_draft_is_rejected_before_writing(self):
        tool = {"name": "工具" * 180000, "inputSchema": {"type": "object"}}
        self.catalog.write_text(json.dumps({"tools": [tool]}, ensure_ascii=False), encoding="utf-8")
        self.assertIn("1 MiB", self.invoke())
        self.assertFalse(self.output.exists())

    def test_competing_writer_keeps_its_file(self):
        create = tempfile.NamedTemporaryFile

        def race(*args, **kwargs):
            self.output.write_bytes(b"first")
            return create(*args, **kwargs)

        with patch("agent_immunity.scaffold.tempfile.NamedTemporaryFile", side_effect=race):
            self.invoke("get_current_time")
        self.assertEqual(self.output.read_bytes(), b"first")
        self.assertEqual(set(self.output.parent.iterdir()), {self.catalog, self.output})
