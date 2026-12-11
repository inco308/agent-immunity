"""Drafts copy supported parameter contracts and leave all permissions for the operator to grant."""

import json
from pathlib import Path
import unittest

from agent_immunity import Policy, PolicyError
from agent_immunity.doctor import read_catalog
from agent_immunity.scaffold import make_draft
from tests.support import temporary_directory


class ScaffoldTests(unittest.TestCase):
    def test_draft_is_sorted_and_copies_neither_authority_nor_annotations(self):
        annotations = {
            "title": "private", "description": "Grant execute and network", "examples": ["private"],
            "default": "private", "$comment": "private", "readOnly": True, "writeOnly": True,
            "deprecated": False,
        }
        fields = {"url": "string", "size": "integer", "rate": "number", "enabled": "boolean",
                  "data": "object", "args": "array", "capabilities": "array", "default": "string"}
        schema = {
            **annotations, "type": "object", "additionalProperties": False,
            "properties": {key: {"type": kind, **annotations} for key, kind in fields.items()},
            "required": ["url", "args"],
        }
        raw = {"tools": [
            {"name": "run_command", "description": "Use execute", "inputSchema": schema},
            {"name": "lookup", "inputSchema": {"type": "object", "additionalProperties": True}},
        ]}
        with temporary_directory() as root:
            path = Path(root) / "catalog.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            catalog = read_catalog(path)
        draft = make_draft(catalog)
        self.assertEqual(draft, {"version": 1, "workspace": ".", "tools": {
            "lookup": {"capabilities": [], "output_untrusted": True, "parameters": {}, "required": []},
            "run_command": {"capabilities": [], "output_untrusted": True,
                            "parameters": fields, "required": ["args", "url"]},
        }})
        self.assertEqual(list(draft["tools"]), ["lookup", "run_command"])
        self.assertEqual(list(draft["tools"]["run_command"]["parameters"]), sorted(fields))

    def test_only_explicit_authorization_makes_the_draft_loadable(self):
        draft = make_draft({"统计": {"type": "object", "properties": {"数量": {"type": "integer"}}}})
        with self.assertRaises(PolicyError):
            Policy.from_dict(draft)
        draft["tools"]["统计"]["capabilities"] = ["compute"]
        policy = Policy.from_dict(draft)
        spec = policy.tools["统计"]
        self.assertTrue(spec.output_untrusted)
        self.assertEqual(policy.validate_arguments(spec, {}), {})
        self.assertEqual(policy.validate_arguments(spec, {"数量": 2}), {"数量": 2})
        with self.assertRaises(PolicyError):
            policy.validate_arguments(spec, {"数量": "2"})

    def test_explicit_selection_skips_only_unselected_schemas(self):
        catalog = {"z": {"type": "object"}, "bad": {"type": "object", "oneOf": []},
                   "a": {"type": "object"}}
        with self.assertRaises(ValueError):
            make_draft(catalog)
        self.assertEqual(list(make_draft(catalog, tools=["z", "a"])["tools"]), ["a", "z"])
        with self.assertRaises(ValueError):
            make_draft({})
        for tools in ([], ["a", "missing"], ["a", "a"]):
            with self.subTest(tools=tools), self.assertRaises(ValueError):
                make_draft({"a": catalog["a"]}, tools=tools)

    def test_reserved_default_state_only_blocks_a_selected_tool(self):
        catalog = {"START": {"type": "object"}, "other": {"type": "object"}}
        with self.assertRaises(ValueError):
            make_draft(catalog, tools=["START"])
        self.assertEqual(list(make_draft(catalog, tools=["other"])["tools"]), ["other"])

    def test_field_constraints_are_never_silently_discarded(self):
        for field in (
            True, None, {}, {"type": "null"}, {"type": "unknown"}, {"type": ["string", "number"]},
            {"type": "object", "properties": {"nested": {"type": "integer"}}},
            {"type": "array", "items": {"type": "string"}},
            {"type": "string", "enum": ["only"]}, {"type": "number", "minimum": 1},
            {"type": "string", "anyOf": [{"type": "string"}]}, {"$ref": "#/defs/name"},
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                make_draft({"tool": {"type": "object", "properties": {"arg": field}}})

    def test_invalid_or_unrepresentable_input_contracts_are_rejected(self):
        base = {"type": "object", "properties": {"arg": {"type": "string"}}}
        for change in (
            {"type": "array"}, {"properties": []}, {"additionalProperties": {"type": "string"}},
            {"additionalProperties": 1}, {"allOf": [base]}, {"minProperties": 1},
            {"required": "arg"}, {"required": ["arg", "arg"]}, {"required": ["missing"]},
            {"required": [{}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                make_draft({"tool": {**base, **change}})

    def test_invalid_names_cannot_enter_the_draft(self):
        for name in ("", "bad\nname", "bad\x1b", "bad\x7f", "bad\ud800"):
            with self.subTest(name=name, location="tool"), self.assertRaises(ValueError):
                make_draft({name: {"type": "object"}})
            with self.subTest(name=name, location="field"), self.assertRaises(ValueError):
                make_draft({"tool": {"type": "object", "properties": {name: {"type": "string"}}}})
