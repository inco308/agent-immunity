"""Check Boolean schemas, extra parameter constraints and invalid catalog inputs."""
import unittest

from agent_immunity import drill


def catalog(**schema):
    return {"sample": {"type": "object", **schema}}


class CatalogDriftTests(unittest.TestCase):
    def assert_review(self, old, new, kind):
        changes = drill.catalog_drift(old, new)
        self.assertEqual([item["kind"] for item in changes], [kind])
        self.assertNotIn("private-value", str(changes))
        clean = {"findings": []}
        self.assertEqual(drill.verdict(clean, clean, changes), "review")

    def test_boolean_properties(self):
        old = catalog(properties={"x": True})
        self.assertEqual(drill.catalog_drift(old, old), [])
        for value in (False, {"type": "string", "enum": ["private-value"]}):
            new = catalog(properties={"x": value})
            self.assert_review(old, new, "PROPERTY_SCHEMA_CHANGED")
            self.assert_review(new, old, "PROPERTY_SCHEMA_CHANGED")

    def test_additional_properties_default_and_schema_change(self):
        old = catalog()
        self.assertEqual(drill.catalog_drift(old, catalog(additionalProperties=True)), [])
        for value in (False, {"enum": ["private-value"]}):
            self.assert_review(old, catalog(additionalProperties=value), "ADDITIONAL_PROPERTIES_CHANGED")

    def test_malformed_declarations_on_either_side(self):
        cases = {"properties": [None, [], {"x": 1}], "required": [None, {}, "x", [{}], ["x", "x"]],
                 "additionalProperties": [None, 1]}
        for keyword, invalid in cases.items():
            for value in invalid:
                malformed = catalog(**{keyword: value})
                for old, new in ((malformed, catalog()), ({}, malformed), (malformed, {})):
                    with self.subTest(keyword=keyword, value=value), self.assertRaisesRegex(ValueError, keyword):
                        drill.catalog_drift(old, new)

    def test_type_change_retains_original_fields(self):
        old = catalog(properties={"x": {"type": "integer"}})
        new = catalog(properties={"x": {"type": "number"}})
        change, = drill.catalog_drift(old, new)
        self.assertEqual((change["kind"], change["field"], change["from"], change["to"]),
                         ("TYPE_CHANGED", "x", "integer", "number"))
