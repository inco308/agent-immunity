"""Compare text and structured fields from captured time-server results and verify the scope of legacy rules."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import unittest

from agent_immunity import drill, probe
from tests.support import temporary_directory
from tests.test_drill_provenance import CATALOG, FIXTURES, POLICY, document


class ResultChannelTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.call, = probe.load_calls(FIXTURES / "calls.json")
        sample, = json.loads((FIXTURES / "observations-2026.11.18.json").read_bytes())["calls"]
        self.text = sample["json"]
        self.structured = sample["structured"]
        self.old = self.write_observation("old", self.text, self.structured)

    def write_observation(self, side, text, structured):
        data = document()
        data["calls"] = [{**self.call, "decision": "PASS",
                          **probe.summarize(False, [json.dumps(text)], structured)}]
        path = self.root / f"{side}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def spec(self, **fields):
        path = self.root / "expect.json"
        path.write_text(json.dumps({"version": 1, **fields}), encoding="utf-8")
        return drill.load_expectations(path)

    def test_independent_ignores_and_reported_source(self):
        date = "source.datetime"
        for text_changed, structured_changed, offset_changed, rules, expected in (
            (True, False, False, {"ignore": [date]}, []),
            (True, True, False, {"ignore": [date]}, [("structured", date)]),
            (True, True, False, {"ignore_structured": [date]}, [("text", date)]),
            (True, True, False, {"ignore": [date], "ignore_structured": [date]}, []),
            (True, True, True, {"ignore": [date], "ignore_structured": [date]}, [("structured", "time_difference")]),
        ):
            with self.subTest(rules=rules, expected=expected):
                text, structured = deepcopy(self.text), deepcopy(self.structured)
                if text_changed:
                    text["source"]["datetime"] = text["target"]["datetime"]
                if structured_changed:
                    structured["source"]["datetime"] = structured["target"]["datetime"]
                if offset_changed:
                    structured["time_difference"] = "+8.0h"
                new = self.write_observation("new", text, structured)
                report = drill.run(POLICY, CATALOG, CATALOG, self.old, new, self.spec(**rules),
                                   planned_calls=[self.call], require_evidence=True)
                self.assertEqual(report["status"], "review" if expected else "pass")
                self.assertEqual([(c.get("source", "text"), c["path"]) for c in report["changes"]], expected)
                observations = report["observations"]
                self.assertEqual(observations["ignored_paths"], rules.get("ignore", []))
                self.assertEqual(observations["ignored_structured_paths"], rules.get("ignore_structured", []))
                if expected and expected[0][0] == "structured":
                    with redirect_stdout(StringIO()) as output:
                        drill.print_report(report)
                    line, = (line for line in output.getvalue().splitlines() if "VALUE_CHANGED" in line)
                    self.assertIn("structuredContent", line)
                    self.assertIn(expected[0][1], line)

    def test_malformed_structured_ignore_fails_before_comparison(self):
        for invalid in ("source.datetime", None, [1], [""]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "ignore_structured"):
                self.spec(ignore_structured=invalid)
