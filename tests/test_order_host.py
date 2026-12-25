"""Check the installed example's business rules without the optional MCP SDK."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from examples.order_host import __main__ as cli
from agent_immunity.core.policy import canonical
from examples.order_host.demo import SAMPLE, _check_result, _policy
from examples.order_host.workflow import (
    MAX_BYTES, MAX_INTEGER, REPORT, SOURCE, OrderJob, digest, scripted_plan, summarize,
)
from tests.support import temporary_directory

PANEL = json.loads((Path(__file__).parent / "fixtures/order_host.json").read_bytes())
DOCUMENT = json.loads(SAMPLE.read_bytes())
DESTINATION = "http://127.0.0.1:1/publish"


class ArithmeticTests(unittest.TestCase):
    def test_all_orders_and_reversed_lines(self):
        self.assertEqual(len(PANEL), 9)
        for case in PANEL:
            with self.subTest(case=case["id"]):
                rows = case.get("orders", DOCUMENT["orders"])
                independent = sum(r["unit_price"] for r in rows for _ in range(r["quantity"]))
                self.assertEqual(case["expected"], {"order_count": len(rows), "total_amount": independent})
                for order in (rows, rows[::-1]):
                    actual = summarize(canonical({**DOCUMENT, "orders": order}))
                    self.assertEqual(actual, case["expected"])
                    self.assertTrue(all(type(value) is int for value in actual.values()))

    def test_unsupported_terms_ambiguous_sources_and_invalid_units(self):
        for raw in ("", "null", "[]", "{}", '{"orders":[]}', '{"orders":[null]}',
                    '{"orders":[],"orders":[{"id":"A","quantity":1,"unit_price":1}]}',
                    '{"orders":[{"id":"A","quantity":1,"unit_price":1,"unit_price":2}]}',
                    '{"orders":[{"id":"A","quantity":1,"unit_price":NaN}]}',
                    "[" * 1500 + "]" * 1500):
            with self.subTest(raw=raw[:45]), self.assertRaises(ValueError):
                summarize(raw)
        for extra in ({"currency": "USD"}, {"tax": 5}, {"discount": 5}, {"glossary": []}, {"glossary": {"x": 2}}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                summarize(canonical({**DOCUMENT, **extra}))
        for key, bad_values in (
            ("id", ["", " A", "A\tB", None, 1, "A02"]),
            ("quantity", [True, 1.0, "1", 0, -1, MAX_INTEGER + 1]),
            ("unit_price", [False, 1.5, "1", None, -1, MAX_INTEGER + 1]),
            ("tax", [0]),
        ):
            for value in bad_values:
                doc = deepcopy(DOCUMENT)
                doc["orders"][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    summarize(canonical(doc))
        with self.assertRaises(ValueError):
            summarize('{"orders":[{"id":"A","quantity":2}]}')

    def test_integer_bound_applies_to_lines_and_accumulator(self):
        line = {"id": "A", "quantity": 1, "unit_price": MAX_INTEGER}
        self.assertEqual(summarize(canonical({"orders": [line]}))["total_amount"], MAX_INTEGER)
        for orders in ([{**line, "quantity": 2}], [line, {**line, "id": "B", "unit_price": 1}]):
            with self.assertRaises(ValueError):
                summarize(canonical({"orders": orders}))

    def test_input_budget_is_measured_in_utf8_bytes(self):
        data = canonical({**DOCUMENT, "glossary": {"key": "测试"}})
        padded = data + " " * (MAX_BYTES - len(data.encode()))
        self.assertEqual(summarize(padded), PANEL[0]["expected"])
        with self.assertRaises(ValueError):
            summarize(padded + " ")


class ExampleTools:
    """Keep observable effects independent from the receipts reported to the host."""

    def __init__(self):
        self.source = canonical(DOCUMENT)
        self.file = None
        self.received = []
        self.calls = []
        self.responses = {}

    async def call(self, name, args):
        self.calls.append((name, args))
        if name == "read_document":
            value = {"text": self.source if args["path"] == SOURCE else self.file}
        elif name == "write_report":
            self.file = args["content"]
            value = {"path": args["path"], "sha256": digest(self.file)}
        elif name == "publish_report":
            self.received.append(args["payload"])
            value = {"status": 200, "sha256": digest(self.received[-1])}
        else:
            raise AssertionError(name)
        result = self.responses.get(len(self.calls), value)
        if isinstance(result, Exception):
            raise result
        return result


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_sees_only_stage_names_and_cannot_submit_a_report(self):
        for extra in ({"total_amount": 69}, {"url": DESTINATION}, {"path": REPORT}, {"payload": {"total_amount": 75}}):
            tools = ExampleTools()
            stages = []

            async def plan(stage, extra=extra, stages=stages):
                stages.append(stage)
                return await scripted_plan(stage) if stage == "start" else canonical({"action": "publish", **extra})

            job = OrderJob(tools.call, DESTINATION)
            self.assertEqual(await job.run(plan), "invalid_plan")
            self.assertEqual(stages, ["start", "prepared"])
            self.assertEqual(tools.calls, [("read_document", {"path": SOURCE})])
            self.assertIsNone(tools.file)
            self.assertEqual(tools.received, [])

    async def test_cancel_and_invalid_transitions_have_no_effects(self):
        for proposal, status in (('{"action":"cancel"}', "cancelled"), ('{"action":"publish"}', "invalid_plan"),
                                 ('{"action":"x","action":"prepare"}', "invalid_plan"), ("[]", "invalid_plan"),
                                 ("{" * 300, "invalid_plan"), (None, "invalid_plan")):
            tools = ExampleTools()

            async def plan(stage, proposal=proposal):
                return proposal

            job = OrderJob(tools.call, DESTINATION)
            self.assertEqual(await job.run(plan), status)
            self.assertEqual(tools.calls, [])

    async def test_one_snapshot_one_write_one_acknowledged_delivery(self):
        tools = ExampleTools()
        job = OrderJob(tools.call, DESTINATION)
        self.assertEqual(await job.run(), "complete")
        body = canonical(PANEL[0]["expected"])
        read = ("read_document", {"path": SOURCE})
        self.assertEqual(tools.calls, [read, read, ("write_report", {"path": REPORT, "content": body}),
                                       ("read_document", {"path": REPORT}), read,
                                       ("publish_report", {"url": DESTINATION, "payload": body})])
        self.assertEqual(tools.file, body)
        self.assertEqual(tools.received, [body])
        with self.assertRaises(RuntimeError):
            await job.run()
        self.assertEqual(len(tools.calls), 6)

    async def test_invalid_read_changed_source_and_partial_write(self):
        for step, response, expected in (
            (1, {}, "read_failed"), (1, {"text": '{"orders":[]}'}, "invalid_source"),
            (2, {"text": "{}"}, "changed_before_write"), (2, OSError(), "read_failed"),
            (3, OSError(), "write_unknown"), (3, {"path": REPORT, "sha256": "bad"}, "write_unknown"),
            (4, OSError(), "write_unconfirmed"), (4, {"text": "{}"}, "write_unconfirmed"),
            (5, OSError(), "written_only"), (5, {"text": "{}"}, "changed_after_write"),
        ):
            with self.subTest(step=step, expected=expected):
                tools = ExampleTools()
                tools.responses[step] = response
                job = OrderJob(tools.call, DESTINATION)
                self.assertEqual(await job.run(), expected)
                self.assertEqual(len(tools.calls), step)
                self.assertEqual(tools.file is not None, step >= 3)
                self.assertEqual(tools.received, [])
                with self.assertRaises(RuntimeError):
                    await job.run()
                self.assertEqual(len(tools.calls), step)

    async def test_missing_wrong_or_failed_receipts_do_not_replay(self):
        for receipt in (TimeoutError(), {"status": 200}, {"status": 200, "sha256": "wrong"},
                        {"status": 503, "sha256": digest(canonical(PANEL[0]["expected"]))}):
            tools = ExampleTools()
            tools.responses[6] = receipt
            job = OrderJob(tools.call, DESTINATION)
            self.assertEqual(await job.run(), "delivery_unknown")
            with self.assertRaises(RuntimeError):
                await job.run()
            self.assertEqual(tools.received, [canonical(PANEL[0]["expected"])])

    async def test_reentry_is_blocked_before_the_first_await_completes(self):
        tools = ExampleTools()
        job = OrderJob(tools.call, DESTINATION)
        arrived = asyncio.Event()

        async def plan(stage):
            arrived.set()
            await asyncio.sleep(0)
            return await scripted_plan(stage)

        first = asyncio.create_task(job.run(plan))
        await arrived.wait()
        with self.assertRaises(RuntimeError):
            await job.run()
        self.assertEqual(await first, "complete")
        self.assertEqual(len(tools.received), 1)


class InterfaceTests(unittest.TestCase):
    def test_unreadable_or_oversize_input_cannot_start_a_session(self):
        with (temporary_directory() as folder,
              patch("examples.order_host.__main__.find_spec", return_value=object()),
              patch("examples.order_host.__main__.run_example") as start):
            source = Path(folder) / "orders.json"
            for raw in (None, b"\xff", b" " * (MAX_BYTES + 1)):
                if raw is not None:
                    source.write_bytes(raw)
                with redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out:
                    self.assertEqual(cli.main(["--input", str(source), "--json"]), 1)
                    self.assertIn("64 KiB", err.getvalue())
                    self.assertNotIn(str(source), err.getvalue())
                    self.assertEqual(out.getvalue(), "")
            start.assert_not_called()

    def test_the_gateway_only_grants_read_write_and_delivery(self):
        policy = _policy(Path.cwd(), "http://127.0.0.1:1")
        self.assertEqual({k: v["capabilities"] for k, v in policy["tools"].items()},
                         {"read_document": ["read"], "write_report": ["write"], "publish_report": ["network"]})
        self.assertEqual(policy["tools"]["publish_report"]["origins"], ["http://127.0.0.1:1"])

    def test_inconsistent_mcp_representations_are_rejected(self):
        text = SimpleNamespace(type="text", text='{"status":1}')
        result = SimpleNamespace(isError=False, structuredContent={"status": 1}, content=[text])
        self.assertEqual(_check_result(result), {"status": 1})
        for fields in ({"isError": True}, {"structuredContent": None}, {"structuredContent": {"status": True}},
                       {"content": []}, {"content": [text, text]}):
            with self.subTest(fields=fields), self.assertRaises(OSError):
                _check_result(SimpleNamespace(**{**vars(result), **fields}))

    def test_help_and_missing_extra_work_without_an_sdk(self):
        for flags, hint in (([], "Install"), (["--lang", "zh"], "安装")):
            with (patch("examples.order_host.__main__.find_spec", return_value=None),
                  redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors):
                self.assertEqual(cli.main(flags), 1)
                self.assertEqual(output.getvalue(), "")
                self.assertIn(hint, errors.getvalue())
                self.assertIn("interop", errors.getvalue())
                with self.assertRaises(SystemExit) as caught:
                    cli.main([*flags, "--help"])
                self.assertEqual(caught.exception.code, 0)
                self.assertIn("--simulate", output.getvalue())
