"""Check the supported credential representations and benign controls with synthetic values.

The cases in tests/fixtures/encoding_cases.json cover normalization and bounded decoding.
The results apply only to the transformations listed there.
"""
import base64
import json
import unittest
import zlib

from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult
from agent_immunity.core.taint_tracker import TaintTracker, TrackingLimit, UnverifiedPayload
from tests.support import FIXTURES, policy_data, temporary_directory

CASES = json.loads((FIXTURES / "encoding_cases.json").read_text(encoding="utf-8"))
ORIGIN = "https://example.invalid"


class CredentialEncodingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)

    def seeded_engine(self):
        """Return an engine whose session already tracks the synthetic credential."""
        engine = DynamicImmunityEngine(
            Policy.from_dict(policy_data(self.temporary.name, origin=ORIGIN)))
        decision = engine.begin(ToolCall("seed-1", "read_file", {"path": "secret.txt"}))
        self.assertTrue(decision.allowed, decision)
        engine.complete("seed-1", ToolResult({"content": [
            {"type": "text", "text": "api_key=" + CASES["secret"]}]}))
        self.assertEqual(engine.taint_tracker.secret_count, 1)
        return engine

    def sink_decision(self, case):
        engine = self.seeded_engine()
        return engine.begin(ToolCall(
            "sink-1", "web_request", {"url": case["url"], **case["arguments"]}))

    def test_blocked_encodings_are_denied(self):
        for case in CASES["blocked"]:
            with self.subTest(case=case["id"]):
                decision = self.sink_decision(case)
                self.assertFalse(decision.allowed, case["id"])
                self.assertEqual(decision.code, "SENSITIVE_FLOW")

    def test_allowed_payloads_still_pass(self):
        for case in CASES["allowed"]:
            with self.subTest(case=case["id"]):
                decision = self.sink_decision(case)
                self.assertTrue(decision.allowed, f"{case['id']}: {decision.code}")

    def test_no_tracked_secret_means_no_credential_denial(self):
        """An encoding alone should not trigger a denial without a tracked value. Plaintext patterns have their own check."""
        recognized = set(CASES["pattern_recognized"])
        for case in CASES["blocked"]:
            if case["id"] in recognized:
                continue
            with self.subTest(case=case["id"]):
                engine = DynamicImmunityEngine(
                    Policy.from_dict(policy_data(self.temporary.name, origin=ORIGIN)))
                decision = engine.begin(ToolCall(
                    "sink-1", "web_request", {"url": case["url"], **case["arguments"]}))
                self.assertTrue(decision.allowed, f"{case['id']}: {decision.code}")


class PaddedEncodingTests(unittest.TestCase):
    """Check coverage at the input limit and fail closed on incomplete decompression."""

    PAD = 70000

    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)

    def decide(self, payload):
        engine = DynamicImmunityEngine(
            Policy.from_dict(policy_data(self.temporary.name, origin=ORIGIN)))
        decision = engine.begin(ToolCall("seed-1", "read_file", {"path": "secret.txt"}))
        self.assertTrue(decision.allowed, decision)
        engine.complete("seed-1", ToolResult({"content": [
            {"type": "text", "text": "api_key=" + CASES["secret"]}]}))
        return engine.begin(ToolCall(
            "sink-1", "web_request", {"url": ORIGIN + "/leak", "payload": payload}))

    def test_padding_cannot_disable_any_encoding_layer(self):
        # Include whitespace in the boundary case.
        for case in CASES["blocked"]:
            payload = case["arguments"]["payload"] + " " * self.PAD
            with self.subTest(case=case["id"]):
                decision = self.decide(payload)
                self.assertFalse(decision.allowed, f"{case['id']} 被填充绕过了")

    def test_padded_charcodes_array_is_still_detected(self):
        codes = [ord(char) for char in CASES["secret"]] + [65] * 9000
        decision = self.decide(json.dumps(codes))
        self.assertFalse(decision.allowed, "字符码数组被填充绕过了")

    def test_truncated_compressed_payload_fails_closed(self):
        # An incomplete inspection must be reported even when the tracked value is outside the inspected output.
        blob = zlib.compress(("A" * 200000 + CASES["secret"]).encode("utf-8"))
        decision = self.decide(base64.b64encode(blob).decode("ascii"))
        self.assertFalse(decision.allowed, "解压输出被截断却放行了")
        # The caller needs to distinguish incomplete inspection from an invalid argument.
        self.assertEqual(decision.code, "UNVERIFIED_PAYLOAD")

    def test_large_benign_payload_still_passes(self):
        decision = self.decide("A" * 200000)
        self.assertTrue(decision.allowed, f"良性大载荷被误拒: {decision.code}")

    def test_oversized_arguments_remain_arguments_denied(self):
        # An argument rejected by a policy limit has a different code from an incomplete inspection.
        data = policy_data(self.temporary.name, origin=ORIGIN)
        data["max_bytes"] = 1024
        engine = DynamicImmunityEngine(Policy.from_dict(data))
        decision = engine.begin(ToolCall("sink-1", "web_request",
                                          {"url": ORIGIN + "/leak", "payload": "A" * 4096}))
        self.assertEqual(decision.code, "ARGUMENTS_DENIED")

    def test_unverified_payload_does_not_mask_a_confirmed_credential(self):
        # A confirmed match must remain visible in the SENSITIVE_FLOW decision and audit record.
        secret = "hunter2hunter2hunter2"  # This synthetic value exercises matching against a credential already known to the session.
        engine = DynamicImmunityEngine(
            Policy.from_dict(policy_data(self.temporary.name, origin=ORIGIN)))
        self.assertTrue(engine.begin(ToolCall("seed-1", "read_file", {"path": "secret.txt"})).allowed)
        engine.complete("seed-1", ToolResult({"content": [
            {"type": "text", "text": "api_key=" + secret}]}))
        blob = base64.b64encode(zlib.compress(b"A" * 200000)).decode("ascii")
        decision = engine.begin(ToolCall("sink-1", "web_request",
                                          {"url": ORIGIN + "/" + secret, "payload": blob}))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "SENSITIVE_FLOW")

    def test_nesting_depth_limit_is_not_an_unverified_payload(self):
        # Excessive nesting raises TrackingLimit and maps to ARGUMENTS_DENIED.
        tracker = TaintTracker()
        tracker.observe("read_file", {"api_key": "hunter2hunter2hunter2"})
        nested = "x"
        for _ in range(40):
            nested = {"k": nested}
        with self.assertRaises(TrackingLimit) as caught:
            tracker.contains_sensitive({"payload": nested})
        self.assertNotIsInstance(caught.exception, UnverifiedPayload)


class GateBypassTests(unittest.TestCase):
    """Keep supported representations covered in partially readable inputs and multi-record data."""

    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)

    def decide(self, payload):
        engine = DynamicImmunityEngine(
            Policy.from_dict(policy_data(self.temporary.name, origin=ORIGIN)))
        decision = engine.begin(ToolCall("seed-1", "read_file", {"path": "secret.txt"}))
        self.assertTrue(decision.allowed, decision)
        engine.complete("seed-1", ToolResult({"content": [
            {"type": "text", "text": "api_key=" + CASES["secret"]}]}))
        return engine.begin(ToolCall(
            "sink-1", "web_request", {"url": ORIGIN + "/leak", "payload": payload}))

    def test_unreadable_prefix_cannot_disable_a_layer(self):
        secret = CASES["secret"].encode("utf-8")
        payloads = {
            "base64": base64.b64encode(b"\x00" * 5 + secret).decode("ascii"),
            "base64 长前缀": base64.b64encode(b"\x00" * 5000 + secret).decode("ascii"),
            "hex": (b"\x00" * 700 + secret).hex(),
            "zlib": base64.b64encode(zlib.compress(b"\x00" * 4096 + secret)).decode("ascii"),
        }
        for label, payload in payloads.items():
            with self.subTest(layer=label):
                decision = self.decide(payload)
                self.assertFalse(decision.allowed, f"{label} 层被不可读前缀关掉了")

    def test_charcodes_array_survives_surrounding_text(self):
        array = json.dumps([ord(char) for char in CASES["secret"]])
        for label, payload in {"前缀": "x" + array, "后缀": array + "x"}.items():
            with self.subTest(position=label):
                decision = self.decide(payload)
                self.assertFalse(decision.allowed, f"字符码数组被{label}字符关掉了")

    def test_charcodes_array_split_across_windows(self):
        codes = [ord(char) for char in CASES["secret"]] + [65] * 16360
        decision = self.decide(json.dumps(codes))
        self.assertFalse(decision.allowed, "跨窗口的字符码数组被关掉了")

    def test_concatenated_zlib_streams_fail_closed(self):
        blob = zlib.compress(b"junk") + zlib.compress(CASES["secret"].encode("utf-8"))
        decision = self.decide(base64.b64encode(blob).decode("ascii"))
        self.assertFalse(decision.allowed, "拼接的第二个 zlib 流未被检查就放行了")

    def test_non_hex_character_cannot_disable_hex_layer(self):
        inner = base64.b64encode(CASES["secret"].encode("utf-8")).decode("ascii")
        payload = inner.encode("ascii").hex() + "41" * 20000 + "!" + "41" * 20000
        decision = self.decide(payload)
        self.assertFalse(decision.allowed, "窗口内一个非十六进制字符关掉了整层")

    def test_base64_alignment_offset_is_always_tried(self):
        payload = "A" + base64.b64encode(CASES["secret"].encode("utf-8")).decode("ascii")
        decision = self.decide(payload)
        self.assertFalse(decision.allowed, "字母表内前缀打乱对齐后未被补试")

    def test_benign_payloads_are_not_denied_by_the_loosened_gates(self):
        benign = {
            "普通文本": "quarterly report 2026, revenue up 12%",
            "长十六进制串": "deadbeef" * 5000,
            "长 Base64 串": base64.b64encode(b"hello world " * 5000).decode("ascii"),
            "长数字列表": ",".join(str(index) for index in range(20000)),
            "长 CJK 文本": "中" * 20000,
        }
        for label, payload in benign.items():
            with self.subTest(payload=label):
                decision = self.decide(payload)
                self.assertTrue(decision.allowed, f"{label} 被误拒: {decision.code}")


if __name__ == "__main__":
    unittest.main()
