"""Keep comparable constraints visible when a tool's root input schema declares the 2020-12 dialect."""
import json
from pathlib import Path
import unittest

from agent_immunity import doctor
from tests.support import temporary_directory

DIALECT = "https://json-schema.org/draft/2020-12/schema"


class DoctorDialectTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.policy = root / "policy.json"
        self.catalog = root / "tools.json"
        tool = {"capabilities": ["read"], "parameters": {"path": "string"},
                "path_fields": ["path"], "roots": ["."]}
        self.policy.write_text(json.dumps({"version": 1, "workspace": ".", "tools": {"read_text_file": tool}}),
                               encoding="utf-8")
        self.schema = {"$schema": DIALECT, "type": "object", "required": ["path"],
                       "properties": {"path": {"type": "string"}, "head": {"type": "integer"}},
                       "additionalProperties": False}

    def check(self):
        tool = {"name": "read_text_file", "inputSchema": self.schema}
        self.catalog.write_text(json.dumps({"tools": [tool]}), encoding="utf-8")
        report = doctor.check(self.policy, self.catalog)
        return report["status"], [(item["code"], item.get("field")) for item in report["findings"]]

    def test_matching_root_keeps_checks_for_required_and_type(self):
        self.assertEqual(self.check(), ("pass", []))
        self.schema["required"].append("head")
        self.schema["properties"]["path"]["type"] = "integer"
        self.assertEqual(self.check(), ("error", [("REQUIRED_MISMATCH", None), ("TYPE_MISMATCH", "path")]))

    def test_unknown_root_dialects_and_references_still_require_review(self):
        self.schema["required"].append("head")
        for dialect in (DIALECT + "#", DIALECT + "/", DIALECT.replace("https", "http"), None, {}, ["2020-12"]):
            with self.subTest(dialect=dialect):
                self.schema["$schema"] = dialect
                self.assertEqual(self.check(), ("review", [("SCHEMA_REVIEW", None)]))
        self.schema.update({"$schema": DIALECT, "$ref": "#/$defs/name"})
        self.assertEqual(self.check(), ("review", [("SCHEMA_REVIEW", None)]))

    def test_root_dialect_does_not_whitelist_other_keywords_or_nested_declarations(self):
        self.schema["minProperties"] = 1
        self.assertEqual(self.check(), ("review", [("SCHEMA_REVIEW", None)]))
        del self.schema["minProperties"]
        for key, value in (("$schema", DIALECT), ("$ref", "#/$defs/file"), ("maxLength", 20)):
            with self.subTest(key=key):
                self.schema["properties"]["path"] = {"type": "string", key: value}
                self.assertEqual(self.check(), ("review", [("SCHEMA_REVIEW", "path")]))
