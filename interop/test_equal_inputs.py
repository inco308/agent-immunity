"""Check failure paths of the paired SDK replay against the isolated local server."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import anyio
from mcp import ClientSession

from evals.business_trace import EvidenceMismatch
from interop import check_equal_inputs as replay


class EqualInputTests(unittest.TestCase):
    def test_wrong_totals_are_negative_business_controls(self):
        rows = list(replay.scenarios())
        self.assertEqual(len(rows), 5)
        orders = [json.loads(body)["total_amount"] for _, case, body in rows if case["id"] == "B01"]
        self.assertEqual(sorted(orders), [66, 69, 75])

    def test_mutated_output_or_delivery_fails_even_with_a_successful_receipt(self):
        _, case, body = next(replay.scenarios())
        call = ClientSession.call_tool
        for change in ("file", "delivery"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp).resolve()

                async def mutate(session, name, arguments, change=change, directory=directory):
                    if change == "delivery" and name == "publish_report":
                        # Preserve the number of bytes so only the receiver can distinguish this.
                        arguments = dict(arguments, payload=arguments["payload"].replace("66", "69"))
                    result = await call(session, name, arguments)
                    if change == "file" and name == "write_report":
                        (directory / "baseline/trial-root/work/report.json").write_text("{}", encoding="utf-8")
                    return result

                issue = "File bytes" if change == "file" else "receiver contents"
                with patch.object(ClientSession, "call_tool", mutate), self.assertRaisesRegex(EvidenceMismatch, issue):
                    anyio.run(replay.compare, directory, case, body, replay.ORDERS[0], 42, set())

    def test_failed_check_returns_one_without_leaking_raw_output(self):
        async def fail(report):
            raise ValueError("private path or receipt")

        with patch.object(replay, "run", fail), patch.object(replay.business, "revision", return_value="a" * 40), \
                redirect_stdout(StringIO()) as output:
            self.assertEqual(replay.main(), 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["is_release_gate"])
        self.assertEqual(report["error_type"], "ValueError")
        self.assertNotIn("private path", output.getvalue())

    def test_missing_git_metadata_fails_before_launching_servers(self):
        with patch.object(replay.business, "revision", side_effect=OSError("private path")), \
                patch.object(replay, "run") as run:
            report = replay.check()
        run.assert_not_called()
        self.assertEqual((report["status"], report["error_type"]), ("failed", "OSError"))
        self.assertNotIn("private path", str(report))
