"""Verify the order of handshake, paginated discovery, policy fingerprinting and business calls offline."""
import asyncio
from contextlib import nullcontext, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_immunity import Policy, __version__, probe
from agent_immunity.evidence import catalog_digest, policy_digest
from tests.support import FIXTURES, temporary_directory


class ProbeEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.calls = self.root / "calls.json"
        self.calls.write_text('{"version":1,"calls":[{"id":"a","tool":"convert_time"}]}', encoding="utf-8")
        self.output = self.root / "observations.json"
        self.events = []
        self.server = SimpleNamespace(name="mock", version="1.2")
        self.second = "another_tool"

    async def initialize(self):
        self.events.append("initialize")
        return SimpleNamespace(serverInfo=self.server, protocolVersion="2025-06-18",
                               capabilities=SimpleNamespace(tools={}))

    async def list_tools(self, *, params):
        cursor = params.cursor if params is not None else None
        self.events.append(("list", cursor))
        tool = SimpleNamespace(name="convert_time" if cursor is None else self.second,
                               inputSchema={"type": "object", "description": "private-description"})
        return SimpleNamespace(tools=[tool], nextCursor="next" if cursor is None else None)

    async def call_tool(self, tool, arguments):
        self.events.append(("call", tool))
        return SimpleNamespace(content=[], isError=True, meta={"agent_immunity": {"code": "ARGUMENTS_DENIED"}})

    def collect(self, *options):
        modules = {
            "anyio": SimpleNamespace(run=lambda fn: asyncio.run(fn()), fail_after=nullcontext),
            "mcp": SimpleNamespace(ClientSession=lambda *_: nullcontext(self), StdioServerParameters=SimpleNamespace,
                                   types=SimpleNamespace(PaginatedRequestParams=SimpleNamespace)),
            "mcp.client.stdio": SimpleNamespace(stdio_client=lambda _: nullcontext((None, None))),
        }
        argv = ["--calls", str(self.calls), "--output", str(self.output), *options, "--", "fake"]
        with (
            patch.dict(sys.modules, modules),
            patch.object(probe, "version", return_value="1.30.0"),
            redirect_stderr(StringIO()) as errors,
        ):
            result = probe.main(argv)
        self.diagnostics = errors.getvalue()
        self.assertNotIn("private-description", errors.getvalue())
        self.assertNotIn(str(self.root), errors.getvalue())
        return result

    def test_direct_records_all_pages_before_call_and_ignores_forged_decision(self):
        self.assertEqual(self.collect("--record-evidence"), 0)
        self.assertEqual(self.events, ["initialize", ("list", None), ("list", "next"), ("call", "convert_time")])
        raw = self.output.read_text(encoding="utf-8")
        self.assertNotIn("private-description", raw)
        data = json.loads(raw)
        self.assertFalse(data["upstream"]["proxied"])
        self.assertNotIn("decision", data["calls"][0])
        visible = {key: {"type": "object"} for key in ("convert_time", "another_tool")}
        self.assertEqual(data["evidence"], {
            "version": 1, "agent_immunity": __version__, "server_name": "mock", "server_version": "1.2",
            "protocol_version": "2025-06-18", "catalog_sha256": catalog_digest(visible), "policy_sha256": None,
        })

    def test_proxy_receives_same_policy_digest_and_preserves_actual_visible_catalog(self):
        policy = FIXTURES / "upgrade" / "policy.json"
        self.assertEqual(self.collect("--record-evidence", "--policy", str(policy)), 0)
        data = json.loads(self.output.read_text(encoding="utf-8"))
        digest = policy_digest(Policy.load(policy))
        self.assertTrue(data["upstream"]["proxied"])
        self.assertEqual(data["upstream"]["command"][-4:], ["--expected-policy-sha256", digest, "--", "fake"])
        self.assertEqual(data["calls"][0]["decision"], "ARGUMENTS_DENIED")
        self.assertEqual(data["evidence"]["policy_sha256"], digest)
        # Preserve the extra tool observed at the proxy so the later comparison can detect the discrepancy.
        visible = {key: {"type": "object"} for key in ("convert_time", "another_tool")}
        self.assertEqual(data["evidence"]["catalog_sha256"], catalog_digest(visible))

    def test_timeout_reaches_the_proxy_with_its_supported_cap(self):
        policy = FIXTURES / "upgrade" / "policy.json"
        for seconds, expected in ((0.5, 0.5), (120, 120), (600, 300)):
            with self.subTest(seconds=seconds):
                self.assertEqual(self.collect("--policy", str(policy), "--timeout", str(seconds)), 0)
                command = json.loads(self.output.read_bytes())["upstream"]["command"]
                self.assertEqual(float(command[command.index("--timeout") + 1]), expected)

    def test_nested_timeout_has_a_safe_diagnostic(self):
        # Use the same exceptions attribute on Python 3.10, which has no built-in ExceptionGroup.
        group = RuntimeError("private-description")
        group.exceptions = (TimeoutError("private-description"),)
        with patch.object(probe, "_run", side_effect=group):
            self.assertEqual(self.collect("--record-evidence"), 1)
        self.assertIn("timed out", self.diagnostics)
        self.assertFalse(self.output.exists())

    def test_language_preserves_upstream_arguments_and_returned_content(self):
        upstream = ["example-server", "--lang", "upstream-value"]
        observations = [{"id": "a", "text": "上游返回的文本", "structured": {"标签": "原值"}}]
        for prefix in ([], ["--lang", "zh"]):
            with (self.subTest(prefix=prefix), patch.dict(sys.modules, {"anyio": SimpleNamespace()}),
                  patch.object(probe, "version", return_value="1.30.0"),
                  patch.object(probe, "_run", return_value=observations) as observed):
                self.assertEqual(probe.main([*prefix, "--calls", str(self.calls), "--output", str(self.output),
                                             "--", *upstream]), 0)
                self.assertEqual(observed.call_args.args[0], upstream)
                data = json.loads(self.output.read_bytes())
                self.assertEqual(data["calls"], observations)
                self.assertEqual(data["upstream"]["command"], upstream)

    def test_missing_call_list_reports_selected_language(self):
        for prefix, expected in (([], "Could not read the call list"), (["--lang", "zh"], "调用清单无法读取")):
            with self.subTest(prefix=prefix), redirect_stderr(StringIO()) as errors:
                self.assertEqual(probe.main([*prefix, "--calls", str(self.root / "missing.json"),
                                             "--output", str(self.output), "--", "unused"]), 2)
            self.assertIn(expected, errors.getvalue())
        self.assertFalse(self.output.exists())

    def test_duplicate_across_pages_prevents_calls_and_preserves_existing_output(self):
        self.output.write_bytes(b"previous")
        self.second = "convert_time"
        self.assertEqual(self.collect("--record-evidence"), 1)
        self.assertEqual(self.events, ["initialize", ("list", None), ("list", "next")])
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_invalid_identity_prevents_calls(self):
        for name in (" ", "x" * 257):
            self.events.clear()
            self.server.name = name
            self.assertEqual(self.collect("--record-evidence"), 1)
            self.assertEqual(self.events, ["initialize"])
            self.assertFalse(self.output.exists())

    def test_default_does_not_request_additional_catalog(self):
        self.assertEqual(self.collect(), 0)
        self.assertEqual(self.events, ["initialize", ("call", "convert_time")])
        self.assertNotIn("evidence", json.loads(self.output.read_text(encoding="utf-8")))

    def test_output_cannot_overwrite_call_list_or_policy_even_through_alias(self):
        policy = self.root / "private.json"
        policy.write_text('{"version":1,"workspace":".","tools":{}}', encoding="utf-8")
        for source in (policy, self.calls):
            original = source.read_bytes()
            alias = source.with_suffix(".alias")
            alias.hardlink_to(source)
            for target in (source, alias):
                with self.subTest(target=target):
                    self.output = target
                    self.assertEqual(self.collect("--policy", str(policy)), 2)
                    self.assertEqual(self.events, [])
                    self.assertEqual(target.read_bytes(), original)

    def test_invalid_policy_does_not_start_session(self):
        self.assertEqual(self.collect("--record-evidence", "--policy", str(self.calls)), 2)
        self.assertEqual(self.events, [])
        self.assertFalse(self.output.exists())
