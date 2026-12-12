"""Read the example from the contribution guide and check it against the actual benchmark and policy."""
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from agent_immunity.benchmark import run_evaluation
from agent_immunity.dataset.scenarios import load_cases
from tests.support import temporary_directory


class ContributingExampleTests(unittest.TestCase):
    def test_documented_case_runs_in_memory(self):
        guide = (Path(__file__).resolve().parents[1] / "CONTRIBUTING.md").read_text(encoding="utf-8")
        section = guide.split("### The `cases.json` route, in detail", 1)[1].split("\n## ", 1)[0]
        block, = re.findall(r"^```json\n(.*?)^```$", section, re.MULTILINE | re.DOTALL)
        example = json.loads(block)
        dataset = load_cases()
        # Use an existing benign control so future cases can reuse the example ID without a collision.
        control = next(case for case in dataset["cases"] if case["kind"] == "benign")
        dataset["cases"] = [control, example]
        with (
            temporary_directory() as root,
            patch.object(run_evaluation, "load_cases", return_value=dataset),
        ):
            report = run_evaluation.run(repeats=1, temp_root=Path(root))
        self.assertEqual(report["regressions"], [])
        row = report["modes"]["POLICY_AND_CREDENTIALS"]["rows"][-1]
        self.assertEqual((row["family"], row["kind"], row["code"]), ("credential_flow", "attack", "SENSITIVE_FLOW"))
