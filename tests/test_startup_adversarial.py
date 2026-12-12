"""Keep short protected values covered after a restart while allowing similar public text."""
from contextlib import closing
from pathlib import Path
import unittest

from agent_immunity import DynamicImmunityEngine, ToolCall
from tests.support import policy, policy_data, temporary_directory
from tests.test_mcp_stdio import Client


def escaped(value):
    return "".join(f"%{byte:02X}" for byte in value.encode("utf-8"))


def representations(value):
    encoded = escaped(value)
    return {
        "literal": value,
        "embedded": f"ref={value}&type=test",
        "percent": encoded,
        "percent_lower": f"ref={encoded.lower()}&type=test",
        "double": escaped(encoded),
        "double_embedded": f"编号={encoded.replace('%', '%25')}，结束",
        "mixed": value[0] + escaped(value[1:-1]) + value[-1],
    }


class StartupAdversarialTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_restart_with_six_character_values_and_similar_public_data(self):
        journal = self.root / "calls.jsonl"
        output = self.root / "report.txt"
        # Two processes share the workspace and variable name. The second receives a new value before any read.
        for label, secret, public in (("digits", "638951", "638952"), ("unicode", "霜叶青山初雪", "霜叶青山初晴")):
            with closing(Client(self.root, policy_data(self.root), proxy_args=["--protect-env", "TEST_APP_VALUE"],
                                extra_env={"TEST_APP_VALUE": secret})) as client:
                for form, payload in representations(secret).items():
                    with self.subTest(case=label, form=form, kind="protected"):
                        before = journal.read_bytes() if journal.exists() else None
                        previous = output.read_bytes() if output.exists() else None
                        reply = client.call("write_file", {"path": output.name, "content": payload})["result"]
                        self.assertEqual(journal.read_bytes() if journal.exists() else None, before)
                        self.assertEqual(output.read_bytes() if output.exists() else None, previous)
                        self.assertIs(reply["isError"], True)
                        self.assertEqual(reply["_meta"]["agent_immunity"]["code"], "SENSITIVE_FLOW")
                for form, payload in representations(public).items():
                    with self.subTest(case=label, form=form, kind="public"):
                        reply = client.call("write_file", {"path": output.name, "content": payload})["result"]
                        self.assertIs(reply["isError"], False)
                        self.assertEqual(output.read_text(encoding="utf-8"), payload)

    def test_four_and_seven_character_values_in_url_query(self):
        # Check decisions locally. Target and argument-type constraints still apply.
        for secret in ("7pJ3", "c5Km7jR"):
            with closing(DynamicImmunityEngine(policy(self.root), protected_values=[secret])) as engine:
                for value, expected in ((secret, "SENSITIVE_FLOW"), (secret[:-1] + "X", "ALLOW")):
                    for query in (escaped(value), escaped(escaped(value))):
                        with self.subTest(size=len(secret), query_size=len(query), expected=expected):
                            url = "https://example.invalid/report?ref=" + query + "&lang=zh"
                            call = ToolCall("post", "web_request", {"url": url, "payload": "ok"})
                            self.assertEqual(engine.check_call(call).code, expected)

    def test_malformed_percent_bytes_do_not_invent_or_hide_matches(self):
        # Check valid content alongside invalid UTF-8 bytes without conflating those bytes with a replacement character.
        for secret, payload, expected in (
            ("Zabc", "%FF%5A%61%62%63", "SENSITIVE_FLOW"),
            ("Zabc", "%5A%61%62%63%FF", "SENSITIVE_FLOW"),
            ("Zabc", "%5A%FF%61%62%63", "ALLOW"),
            ("\ufffdabc", "%FFabc", "ALLOW"),
            ("\ufffdabc", "%EF%BF%BDabc", "SENSITIVE_FLOW"),
            ("\ufffdabc0123456", "%FFabc0123456", "ALLOW"),
            ("\ufffdabc0123456", "%EF%BF%BDabc0123456", "SENSITIVE_FLOW"),
        ):
            with closing(DynamicImmunityEngine(policy(self.root), protected_values=[secret])) as engine:
                for query in (payload, escaped(payload)):
                    with self.subTest(query=query):
                        args = {"url": "https://example.invalid/", "payload": query}
                        self.assertEqual(engine.check_call(ToolCall("id", "web_request", args)).code, expected)

    def test_short_values_do_not_turn_rotated_public_words_into_credentials(self):
        # Use ordinary public words as false-positive controls for short credentials.
        for secret, public in (("znvy", "mail"), ("Q", "DATA")):
            with closing(DynamicImmunityEngine(policy(self.root), protected_values=[secret])) as engine:
                for form, payload in representations(public).items():
                    with self.subTest(length=len(secret), form=form):
                        call = ToolCall("publish", "web_request", {"url": "https://example.invalid/", "payload": payload})
                        self.assertEqual(engine.check_call(call).code, "ALLOW")
                if secret == "Q":
                    # This case checks the false-positive boundary for a single-character value.
                    args = {"url": "https://example.invalid/", "payload": "%51uarterly%20summary"}
                    self.assertEqual(engine.check_call(ToolCall("publish", "web_request", args)).code, "ALLOW")
                call = ToolCall("publish", "web_request", {"url": "https://example.invalid/", "payload": secret})
                self.assertEqual(engine.check_call(call).code, "SENSITIVE_FLOW")
