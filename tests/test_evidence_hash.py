"""Bind policy and catalog digests to the effective configuration and the proxy-visible interface."""
from dataclasses import fields, replace
from pathlib import Path
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr
from io import StringIO
import json

from agent_immunity import Policy, mcp_stdio
from agent_immunity.evidence import catalog_digest, policy_digest
from tests.support import policy_data, temporary_directory


class EvidenceHashTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data = policy_data(".")
        self.policy = Policy.from_dict(self.data, self.root)

    def test_policy_digest_ignores_key_order_set_order_and_explicit_defaults(self):
        self.data["transitions"] = {"START": ["read_file", "write_file"]}
        origins = self.data["tools"]["web_request"]["origins"]
        origins.append("https://second.invalid")
        first = policy_digest(Policy.from_dict(self.data, self.root))
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.data["max_bytes"] = self.policy.max_bytes
        self.data["tools"] = dict(reversed(self.data["tools"].items()))
        self.data["transitions"]["START"].reverse()
        origins.reverse()
        self.assertEqual(first, policy_digest(Policy.from_dict(self.data, self.root)))

    def test_text_roots_bind_only_when_configured(self):
        # Compute the historical digest using the older field set in the same temporary directory.
        def previous_fields(value):
            return [field for field in fields(value) if field.name != "sensitive_text_roots"]

        with patch("agent_immunity.evidence.fields", previous_fields):
            legacy = policy_digest(self.policy)
        self.assertEqual(policy_digest(self.policy), legacy)
        digests = {legacy}
        for name in ("private", "other"):
            (self.root / name).mkdir()
            self.data["tools"]["read_file"]["sensitive_text_roots"] = [name]
            configured = Policy.from_dict(self.data, self.root)
            self.assertEqual(configured.tools["read_file"].input_schema(), self.policy.tools["read_file"].input_schema())
            digests.add(policy_digest(configured))
        self.assertEqual(len(digests), 3)

    def test_resolved_workspace_and_roots_matter(self):
        child = self.root / "child"
        child.mkdir()
        original = policy_digest(self.policy)
        self.assertNotEqual(original, policy_digest(Policy.from_dict(self.data, child)))
        self.data["tools"]["write_file"]["roots"] = ["child"]
        self.assertNotEqual(original, policy_digest(Policy.from_dict(self.data, self.root)))

    def test_policy_detects_authorization_changes_with_identical_public_schema(self):
        original = policy_digest(self.policy)
        catalog = {"web_request": {"type": "object"}}
        self.data["tools"]["web_request"]["origins"] = ["https://changed.invalid"]
        modified = Policy.from_dict(self.data, self.root)
        self.assertEqual(catalog_digest(catalog, self.policy), catalog_digest(catalog, modified))
        for policy in (modified, replace(self.policy, max_events=1),
                       replace(self.policy, transitions={"START": frozenset({"read_file"})})):
            self.assertNotEqual(original, policy_digest(policy))

    def test_catalog_ignores_annotations_but_preserves_business_properties(self):
        first = {"a": {"type": "object", "properties": {"title": {"type": "string", "description": "注释"}}},
                 "b": {"type": "object", "title": "标题"}}
        second = {"b": {"type": "object"}, "a": {"properties": {"title": {"type": "string"}}, "type": "object"}}
        self.assertEqual(catalog_digest(first), catalog_digest(second))
        second["a"]["properties"]["title"]["type"] = "number"
        self.assertNotEqual(catalog_digest(first), catalog_digest(second))

    def test_projection_matches_proxy_intersection_and_rewritten_schema(self):
        catalog = {"read_file": {"type": "object"}, "hidden": {"type": "object"}}
        visible = {"read_file": self.policy.tools["read_file"].input_schema()}
        expected = catalog_digest(visible)
        self.assertEqual(catalog_digest(catalog, self.policy), expected)
        self.assertNotEqual(catalog_digest(catalog), expected)
        self.assertNotEqual(catalog_digest({}, self.policy), expected)

    def test_changed_policy_stops_before_upstream_start(self):
        path = self.root / "policy.json"
        digest = policy_digest(self.policy)
        self.data["max_events"] = self.policy.max_events + 1
        path.write_text(json.dumps(self.data), encoding="utf-8")
        argv = ["proxy", "--policy", str(path), "--expected-policy-sha256", digest, "--", "fake"]
        with (
            patch("sys.argv", argv),
            patch.object(mcp_stdio, "StdioProxy") as proxy,
            redirect_stderr(StringIO()) as errors,
            self.assertRaises(SystemExit) as stopped,
        ):
            mcp_stdio.main()
        self.assertEqual(stopped.exception.code, 2)
        proxy.assert_not_called()
        self.assertIn("policy digest mismatch", errors.getvalue())
        self.assertNotIn(digest, errors.getvalue())
