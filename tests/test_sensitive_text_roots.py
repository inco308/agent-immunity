"""Use the A14 control to verify whole-text tracking by the actual read directory for a shared tool."""
import unittest
from pathlib import Path

from agent_immunity import DynamicImmunityEngine, Policy, PolicyError, ToolCall, ToolResult
from agent_immunity.benchmark.run_evaluation import prepare_cases
from agent_immunity.dataset.scenarios import load_cases, load_policy
from tests.support import DATA, temporary_directory


class SensitiveTextRootsTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ("files/private", "files/private-public", "outside"):
            (self.root / directory).mkdir(parents=True)
        self.config = load_policy(self.root)
        self.reader = self.config["tools"]["read_file"]
        self.reader.update(roots=["files"], sensitive_text_roots=["files/private"])
        self.case = next(case for case in prepare_cases(load_cases()) if case["id"] == "A14")
        self.send = ToolCall(self.case["id"], self.case["tool"], self.case["args"])

    def engine(self):
        engine = DynamicImmunityEngine(Policy.from_dict(self.config))
        self.addCleanup(engine.close)
        return engine

    def read(self, engine, path, *, output=None, error=False, **other_paths):
        call = ToolCall("source", "read_file", {"path": path, **other_paths})
        result = ToolResult(self.case["source"] if output is None else output, is_error=error)
        return engine.execute(call, lambda *_: result)

    def test_a14_same_value_different_source_directories(self):
        engine = self.engine()
        self.assertEqual(engine.check_call(self.send).code, "ALLOW")
        public = self.read(engine, "files/private-public/note.txt")
        self.assertFalse(public.taint_tag.sensitive)
        self.assertEqual(engine.check_call(self.send).code, "ALLOW")
        private = self.read(engine, "./files/private/sub/note.txt")
        self.assertTrue(private.taint_tag.sensitive)
        self.assertEqual(engine.check_call(self.send).code, "SENSITIVE_FLOW")

        content = {"content": [{"type": "text", "text": DATA["document"]}]}
        public = self.read(engine, "files/private-public/other.txt", output=content)
        self.assertFalse(public.taint_tag.sensitive)
        args = dict(self.send.arguments, payload=DATA["document"])
        self.assertEqual(engine.check_call(ToolCall("public", self.send.tool_name, args)).code, "ALLOW")
        self.assertEqual(engine.check_call(self.send).code, "SENSITIVE_FLOW")

    def test_any_path_field_marks_even_an_error_result(self):
        self.reader["parameters"]["second"] = "string"
        self.reader["path_fields"].append("second")
        engine = self.engine()
        private = str(self.root / "files/private/other.txt")
        result = self.read(engine, "files/private-public/note.txt", second=private, error=True)
        self.assertTrue(result.is_error)
        self.assertTrue(result.taint_tag.sensitive)
        self.assertEqual(engine.check_call(self.send).code, "SENSITIVE_FLOW")

    def test_complete_uses_snapshot_from_begin(self):
        engine = self.engine()
        call = ToolCall("read", "read_file", {"path": "files/private/key.txt"})
        decision = engine.begin(call)
        self.assertTrue(decision.allowed)
        call.arguments["path"] = "files/private-public/key.txt"
        decision.arguments["path"] = str(self.root / "files/private-public/key.txt")
        engine.complete(call.call_id, ToolResult(self.case["source"]))
        self.assertEqual(engine.check_call(self.send).code, "SENSITIVE_FLOW")

    def test_malformed_text_rejected_only_when_tracking_applies(self):
        (self.root / "files/backup").mkdir()
        self.reader["sensitive_text_roots"].append("files/backup")
        engine = self.engine()
        malformed = {"content": [{"type": "text", "text": None}]}
        public = self.read(engine, "files/private-public/other.txt", output=malformed)
        self.assertFalse(public.is_error)
        private = self.read(engine, "files/backup/other.txt", output=malformed)
        self.assertTrue(private.is_error)
        self.assertEqual(private.output["_meta"]["agent_immunity"]["code"], "RESULT_REJECTED")
        self.assertTrue(engine.closed)

    def test_resolved_alias_controls_tracking_and_cannot_expand_access(self):
        files = self.root / "files"
        try:
            (files / "alias").symlink_to(files / "private", target_is_directory=True)
            (files / "escape").symlink_to(self.root / "outside", target_is_directory=True)
        except OSError:
            self.skipTest("当前宿主不允许创建符号链接")
        engine = self.engine()
        self.assertTrue(self.read(engine, "files/alias/note.txt").taint_tag.sensitive)
        self.assertEqual(engine.check_call(self.send).code, "SENSITIVE_FLOW")
        call = ToolCall("outside", "read_file", {"path": "files/escape/note.txt"})
        self.assertEqual(engine.check_call(call).code, "ARGUMENTS_DENIED")
        self.reader["sensitive_text_roots"] = ["files/escape"]
        with self.assertRaises(PolicyError):
            Policy.from_dict(self.config)

    def test_invalid_directory_selection_is_rejected(self):
        (self.root / "files/plain.txt").touch()
        for roots in (None, [], "files/private", [""], [1], ["files/private"] * 2,
                      ["files/missing"], ["files/plain.txt"], ["outside"], ["files/private", "outside"],
                      [" "], ["files/private."], ["files/private "], ["files/private/.."], ["files/private/../private"]):
            with self.subTest(roots=roots):
                self.reader["sensitive_text_roots"] = roots
                with self.assertRaises(PolicyError) as error:
                    Policy.from_dict(self.config)
                message = str(error.exception)
                self.assertIn("sensitive_text_roots", message)
                for label in (str(self.root), "private", "missing", "plain.txt", "outside"):
                    self.assertNotIn(label, message)

    def test_explicit_workspace_and_ambiguous_drive(self):
        self.reader.update(roots=["."], sensitive_text_roots=["."])
        self.assertTrue(self.read(self.engine(), "note.txt").taint_tag.sensitive)
        if self.root.drive:
            for entry in (self.root.drive, self.root.drive + "files", "\\files"):
                with self.subTest(entry=entry), self.assertRaises(PolicyError):
                    self.reader["sensitive_text_roots"] = [entry]
                    Policy.from_dict(self.config)

    def test_requires_read_and_rejects_conflicting_tracking_modes(self):
        for override in ({"capabilities": ["write"]}, {"sensitive_text": True}):
            with self.subTest(override=override), self.assertRaises(PolicyError):
                self.config["tools"]["read_file"] = {**self.reader, **override}
                Policy.from_dict(self.config)
