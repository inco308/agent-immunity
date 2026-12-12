"""Keep host-provided values session-local. Preloading must neither grant access nor record a source call."""
import base64
import unittest

from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult
from agent_immunity.core.taint_tracker import TrackingLimit
from tests.support import DATA, policy_data, temporary_directory


def send(value):
    return ToolCall("post", "web_request", {"url": "https://example.invalid/", "payload": value})


class ProtectedValueTests(unittest.TestCase):
    def setUp(self):
        root = temporary_directory()
        self.addCleanup(root.cleanup)
        self.data = policy_data(root.name)

    def engine(self, values, **limits):
        policy = Policy.from_dict(dict(self.data, **limits))
        engine = DynamicImmunityEngine(policy, protected_values=values)
        self.addCleanup(engine.close)
        return engine

    def test_rotation_and_isolation_before_first_call(self):
        old, new = DATA["bare_value"], DATA["second_secret"]
        values = [old, new]
        engine = self.engine(values)
        values.clear()
        self.assertEqual(engine.state.current, "START")
        self.assertEqual(engine.state.completed_count, 0)
        self.assertFalse(engine.events)
        for value in (new, old):
            for payload in (value, base64.b64encode(value.encode()).decode(), value[::-1]):
                self.assertEqual(engine.check_call(send(payload)).code, "SENSITIVE_FLOW")
        self.assertEqual(engine.check_call(send("public")).code, "ALLOW")
        engine.close()
        self.assertEqual(engine.taint_tracker.secret_count, 0)
        self.assertEqual(engine.check_call(send(old)).code, "SESSION_CLOSED")
        next_engine = self.engine((new,))
        self.assertEqual(next_engine.check_call(send(old)).code, "ALLOW")
        self.assertEqual(next_engine.check_call(send(new)).code, "SENSITIVE_FLOW")

    def test_shared_budget_duplicate_observations_and_overflow(self):
        secret = DATA["secret"]
        engine = self.engine((secret,), max_secrets=1)
        call = ToolCall("read", "document", {})
        result = engine.execute(call, lambda *_: ToolResult({"password": secret}))
        self.assertTrue(result.taint_tag.sensitive)
        self.assertEqual(engine.taint_tracker.secret_count, 1)
        result = engine.execute(call, lambda *_: ToolResult({"password": DATA["bare_value"]}))
        self.assertEqual(result.output["_meta"]["agent_immunity"]["code"], "RESULT_REJECTED")
        self.assertTrue(engine.closed)
        self.assertEqual(engine.taint_tracker.secret_count, 1)

    def test_values_are_literal_and_do_not_bypass_policy(self):
        wrapped = '{"password":"' + DATA["bare_value"] + '"}'
        engine = self.engine([wrapped])
        self.assertEqual(engine.check_call(send(DATA["bare_value"])).code, "ALLOW")
        self.assertEqual(engine.check_call(send(wrapped[::-1])).code, "SENSITIVE_FLOW")
        self.data["transitions"] = {"START": ["document"]}
        constrained = self.engine([DATA["bare_value"]])
        self.assertEqual(constrained.check_call(send("public")).code, "TRANSITION_DENIED")

    def test_reject_bad_values_before_use_without_echo(self):
        first = DATA["bare_value"]
        for invalid in (first, None, {first}, [first, 1], [""], ["   "], [" trailing "],
                        ["<MASKED>"], ["[redacted]"], ["a\x00b"], ["\ud800"], ["界" * 1366]):
            with self.assertRaises(TrackingLimit) as error:
                self.engine(invalid)
            self.assertEqual(str(error.exception), "启动保护值无效或超出策略容量")
        for limits in ({"max_bytes": 10}, {"max_secrets": 1}):
            with self.assertRaises(TrackingLimit):
                self.engine([first, DATA["second_secret"]], **limits)
        self.assertEqual(self.engine(["界" * 1365 + "a"]).taint_tracker.secret_count, 1)
        self.assertEqual(self.engine(["a" * 8, "b" * 8], max_bytes=16).taint_tracker.secret_count, 2)
