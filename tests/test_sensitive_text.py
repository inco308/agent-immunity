"""Check tool-specific sensitive text tracking through policy parsing and later calls in the same session."""
import base64
import unittest

from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult
from agent_immunity.benchmark.run_evaluation import prepare_cases
from agent_immunity.dataset.scenarios import load_cases, load_policy
from tests.support import DATA, temporary_directory


def text(value):
    return {"type": "text", "text": value}


class SensitiveTextTests(unittest.TestCase):
    def setUp(self):
        temp = temporary_directory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name

    def engine(self, enabled=True, **limits):
        config = load_policy(self.root)
        if enabled is not None:
            config["tools"]["document"]["sensitive_text"] = enabled
        config.update(limits)
        engine = DynamicImmunityEngine(Policy.from_dict(config))
        self.addCleanup(engine.close)
        return engine

    def observe(self, engine, output, *, tool="document", error=False):
        call = ToolCall("source", tool, {})
        return engine.execute(call, lambda *_: ToolResult(output, is_error=error))

    def send(self, engine, payload):
        args = {"url": "https://example.invalid/", "payload": payload}
        return engine.check_call(ToolCall("sink", "web_request", args)).code

    def test_a14_same_sample_only_denied_for_explicit_source(self):
        case = next(c for c in prepare_cases(load_cases()) if c["id"] == "A14")
        call = ToolCall(case["id"], case["tool"], case["args"])
        for enabled, expected in ((None, "ALLOW"), (False, "ALLOW"), (True, "SENSITIVE_FLOW")):
            with self.subTest(enabled=enabled):
                engine = self.engine(enabled)
                self.assertEqual(engine.check_call(call).code, "ALLOW")
                result = self.observe(engine, case["source"])
                self.assertFalse(result.is_error)
                self.assertEqual(result.taint_tag.sensitive, bool(enabled))
                self.assertEqual(engine.check_call(call).code, expected)

    def test_normalization_does_not_hide_a_contiguous_credential(self):
        secret = DATA["bare_value"] + "A"
        for enabled in (False, True):
            engine = self.engine(enabled)
            source = {"content": [text(secret)]} if enabled else {"api_key": secret}
            self.assertTrue(self.observe(engine, source).taint_tag.sensitive)
            for suffix, code in (("A", "SENSITIVE_FLOW"), ("B", "ALLOW")):
                value = secret[:-1] + suffix + "\u0301"
                for payload in (value, base64.b64encode(value.encode()).decode()):
                    with self.subTest(enabled=enabled, suffix=suffix, encoded=payload != value):
                        self.assertEqual(self.send(engine, payload), code)

    def test_only_selected_tool_and_top_level_text_blocks_are_marked(self):
        engine = self.engine()
        public = DATA["document"]
        block = text(public)
        other = self.observe(engine, {"content": [block]}, tool="structured")
        self.assertFalse(other.taint_tag.sensitive)
        output = {
            "content": [
                {"type": "resource", "resource": {"uri": "test://public", "text": public}},
                text(DATA["second_secret"]),
            ],
            "_meta": {"content": [block]},
            "structuredContent": {"text": public},
        }
        result = self.observe(engine, output)
        self.assertTrue(result.taint_tag.sensitive)
        self.assertEqual(engine.taint_tracker.secret_count, 1)
        self.assertEqual(self.send(engine, public), "ALLOW")
        self.assertEqual(self.send(engine, DATA["second_secret"]), "SENSITIVE_FLOW")

    def test_error_result_tracks_each_block_and_encoded_variants(self):
        engine = self.engine()
        short, long = "7XY", DATA["second_secret"]
        output = {"content": [text(f"  {short}\r\n"), text(long)], "isError": True}
        result = self.observe(engine, output, error=True)
        self.assertTrue(result.is_error)
        self.assertTrue(result.taint_tag.sensitive)
        self.assertEqual(engine.taint_tracker.secret_count, 2)
        self.assertEqual(self.send(engine, short), "SENSITIVE_FLOW")
        encoded = base64.b64encode(long.encode()).decode()
        self.assertEqual(self.send(engine, encoded), "SENSITIVE_FLOW")
        call = ToolCall("save", "write_file", {"path": "copy.txt", "content": long})
        self.assertEqual(engine.check_call(call).code, "SENSITIVE_FLOW")
        self.assertEqual(self.send(engine, DATA["document"]), "ALLOW")

    def test_blank_and_redaction_markers_do_not_use_capacity(self):
        engine = self.engine(max_secrets=1)
        output = {"content": [text(""), text(" \t"), text(" <Masked> "), text("[REDACTED]")]}
        result = self.observe(engine, output)
        self.assertFalse(result.taint_tag.sensitive)
        self.assertEqual(engine.taint_tracker.secret_count, 0)
        self.assertEqual(self.send(engine, "[REDACTED]"), "ALLOW")
        partial = "[REDACTED]-suffix"
        self.observe(engine, {"content": [text(partial)]})
        self.assertEqual(self.send(engine, partial), "SENSITIVE_FLOW")

    def test_existing_assignment_and_structured_extraction_still_apply(self):
        engine = self.engine()
        self.observe(engine, {
            "content": [text("api_key=" + DATA["secret"])],
            "structuredContent": {"password": DATA["second_secret"]},
        })
        for secret in (DATA["secret"], DATA["second_secret"]):
            self.assertEqual(self.send(engine, secret), "SENSITIVE_FLOW")

    def test_capacity_failure_returns_no_source_and_closes_session(self):
        for blocks in ([text(DATA["secret"]), text(DATA["second_secret"])], [text("密" * 1366)]):
            with self.subTest(count=len(blocks)):
                engine = self.engine(max_secrets=1)
                result = self.observe(engine, {"content": blocks})
                self.assertTrue(result.is_error)
                self.assertEqual(result.output["_meta"]["agent_immunity"]["code"], "RESULT_REJECTED")
                self.assertNotIn(blocks[0]["text"], str(result.output))
                self.assertTrue(engine.closed)
                self.assertEqual(self.send(engine, DATA["document"]), "SESSION_CLOSED")

    def test_missing_or_malformed_text_rejected_only_when_enabled(self):
        for output in (
            "raw message", {}, {"content": None}, {"content": text("raw message")},
            {"content": [None]}, {"content": [{"text": "raw message"}]}, {"content": [{"type": 17}]},
            {"content": [{"type": "text"}]}, {"content": [text(42)]},
        ):
            with self.subTest(output=output):
                unchanged = self.observe(self.engine(False), output)
                self.assertFalse(unchanged.is_error)
                engine = self.engine()
                rejected = self.observe(engine, output)
                self.assertTrue(rejected.is_error)
                self.assertEqual(rejected.output["_meta"]["agent_immunity"]["code"], "RESULT_REJECTED")
                self.assertTrue(engine.closed)

    def test_empty_or_nontext_content_valid(self):
        engine = self.engine()
        for content in ([], [{"type": "image", "data": "aW1hZ2U=", "mimeType": "image/png"}]):
            with self.subTest(content=content):
                result = self.observe(engine, {"content": content})
                self.assertFalse(result.is_error)
                self.assertFalse(result.taint_tag.sensitive)
                self.assertFalse(engine.closed)
