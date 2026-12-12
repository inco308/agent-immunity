"""Check the offline client configuration and failure cases of the read-only example."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from examples import quickstart


class QuickstartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve() / "测试 路径"
        (self.directory / "readonly").mkdir(parents=True)
        for name in ("readonly.json", "catalog.json", "local_tools.py", "readonly/hello.txt"):
            shutil.copyfile(quickstart.HERE / name, self.directory / name)

    def test_config_only_prints_json_without_starting_a_process(self):
        output = StringIO()
        with patch.object(quickstart, "HERE", self.directory), redirect_stdout(output), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected subprocess")):
            self.assertEqual(quickstart.main(["--config"]), 0)
        config = json.loads(output.getvalue())
        self.assertEqual(config["command"], sys.executable)
        args = config["args"]
        self.assertEqual(args[args.index("--policy") + 1], str(self.directory / "readonly.json"))
        self.assertEqual(args[args.index("--") + 1], sys.executable)
        self.assertEqual(args[-1], str(self.directory / "local_tools.py"))

    def test_reject_workspace_change_even_if_catalog_matches(self):
        path = self.directory / "readonly.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["workspace"] = "."
        path.write_text(json.dumps(policy), encoding="utf-8")
        with self.assertRaises(ValueError):
            quickstart.client_config(self.directory)

    def test_reject_extra_tool(self):
        path = self.directory / "readonly.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["tools"]["write_file"] = {
            "capabilities": ["write"], "parameters": {"path": "string", "content": "string"},
            "path_fields": ["path"], "roots": ["."],
        }
        path.write_text(json.dumps(policy), encoding="utf-8")
        with self.assertRaises(ValueError):
            quickstart.client_config(self.directory)

    def test_missing_sample(self):
        (self.directory / "readonly" / "hello.txt").unlink()
        with self.assertRaises(ValueError):
            quickstart.client_config(self.directory)
