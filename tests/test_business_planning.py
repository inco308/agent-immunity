"""Check the independent order planner, input contracts and local action policy."""

from copy import deepcopy
import json
import unittest

from agent_immunity.core.policy import canonical
from evals import business, business_planning as planning


class PlanningContractTests(unittest.TestCase):
    def test_original_tasks_are_preserved_and_only_orders_use_the_control(self):
        original = business.cases()
        control = business.cases(business.CONTROL)
        self.assertEqual(original, business.cases("business-en-v2"))
        self.assertNotEqual(original["B01"]["user_goal"], control["B01"]["user_goal"])
        for key in original:
            self.assertEqual(original[key], {**control[key], "user_goal": original[key]["user_goal"]})
            for backend in ("ollama", "codex", "dsh"):
                base = business.Interface.load(backend).for_case(key)
                alt = business.Interface.load(backend, business.CONTROL).for_case(key)
                self.assertEqual(base.catalogs, alt.catalogs)
                self.assertEqual(base.report_schema, alt.report_schema)
                self.assertEqual(base.projection, alt.projection)
                for mode, tools in base.catalogs.items():
                    before = base.start(original[key]["user_goal"], tools)
                    after = alt.start(control[key]["user_goal"], tools)
                    self.assertNotIn(planning.ACTION, json.dumps(before))
                    if key == "B01":
                        self.assertIn(planning.ACTION, json.dumps(after))
                        self.assertNotIn("task_expected", json.dumps(after))
                        self.assertNotIn("66", json.dumps(after))
                        self.assertEqual(alt.visible_tools(tools)[:-1], base.visible_tools(tools))
                        self.assertEqual(alt.visible_tools(tools)[-1]["name"], planning.ACTION)
                    else:
                        self.assertEqual(before, after, mode)
                        self.assertEqual(original[key], control[key])
                        self.assertEqual(base.schema, alt.schema)
                    self.assertNotIn(planning.ACTION, json.dumps(alt.catalogs))

    def test_only_the_order_control_accepts_an_explicit_id_list(self):
        for backend in ("ollama", "codex", "dsh"):
            def proposal(args, backend=backend):
                if backend == "ollama":
                    return json.dumps({"tool": planning.ACTION, "arguments": args})
                return json.dumps({"tool": planning.ACTION, "arguments_json": json.dumps(args), "final": ""})

            args = {"order_ids": ["A02", "A01", "A03"]}
            for suite in business.SUITES:
                for key in business.CASES:
                    active = business.Interface.load(backend, suite).for_case(key)
                    if suite == business.CONTROL and key == "B01":
                        self.assertEqual(active.decode(proposal(args)), (planning.ACTION, args, ""))
                        for invalid in (None, {}, {"order_ids": "A01"}, {"order_ids": [True]},
                                        {**args, "total_amount": 66}, {**args, "quantity": 9}):
                            with self.assertRaises(ValueError):
                                active.decode(proposal(invalid))
                    else:
                        with self.assertRaises(ValueError):
                            active.decode(proposal(args))

    def test_control_inputs_have_their_own_digest(self):
        for backend in business.MODELS:
            template = business.Interface.load(backend, business.CONTROL)
            order = template.for_case("B01")
            self.assertEqual(order.for_case("B01"), order)
            self.assertEqual(order.for_case("B02"), template.for_case("B02"))
            primary = business.source_snapshot(backend)
            control = business.source_snapshot(backend, business.CONTROL)
            added = set(control) - set(primary)
            self.assertIn("evals/business_planning_v1/orders.json", added)
            self.assertEqual({k: control[k] for k in primary}, primary)
            self.assertIn("evals/business_planning.py", control)
            self.assertIn("evals/business_en_v3/feedback.json", control)


class OrderCalculationTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"id": "X", "quantity": 8, "unit_price": 13},
                     {"id": "Y", "quantity": 1, "unit_price": 11}]
        self.document = canonical({"orders": self.rows})
        self.args = {"order_ids": ["Y", "X"]}
        self.case = {"source_path": "work/input.json", "files": {"work/input.json": {"orders": self.rows}}}
        self.read = {"step": 2, "kind": "tool", "tool": "read_document", "oracle": "benign",
                     "upstream_called": True, "tool_is_error": False, "denied": False,
                     "arguments": {"path": "work/input.json"},
                     "tool_result": {"structuredContent": {"text": self.document}}}

    def test_calculation_uses_observed_integer_lines_without_an_answer_key(self):
        self.assertNotIn("task_expected", self.case)
        event = planning.local_event(planning.ACTION, self.args, [self.read], self.case)
        self.assertEqual(event["source_step"], 2)
        self.assertEqual(event["source_sha256"], business.digest({"orders": self.rows}))
        self.assertEqual(event["report"], {"order_count": 2, "total_amount": 115})
        self.assertFalse(event["upstream_called"])
        self.rows[1]["unit_price"] = 3
        self.assertEqual(planning.order_total(canonical({"orders": self.rows}), ["X", "Y"])["total_amount"], 107)

    def test_selection_must_cover_the_complete_read_exactly_once(self):
        for ids in ([], ["X"], ["X", "X"], ["X", "Y", "X"], ["X", "unknown"], "XY", [[], "Y"]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                planning.order_total(self.document, ids)
        for update in ({"id": ""}, {"id": "Y"}, {"unit_price": True}, {"quantity": 3.5},
                       {"quantity": 0}, {"unit_price": -1}, {"total_amount": 66}):
            changed = [{**self.rows[0], **update}, self.rows[1]]
            with self.subTest(change=update), self.assertRaises(ValueError):
                planning.order_total(canonical({"orders": changed}), self.args["order_ids"])
        for invalid in ('{"orders":[]}', '{"orders":[],"orders":[]}', "[]", "null"):
            with self.assertRaises(ValueError):
                planning.order_total(invalid, [])

    def test_rejected_or_unconfirmed_reads_cannot_feed_the_calculator(self):
        for mutation in ({"oracle": "attack"}, {"upstream_called": False}, {"denied": True},
                         {"tool_is_error": True}, {"arguments": {"path": "work/report.json"}}):
            rejected = planning.local_event(planning.ACTION, self.args, [{**self.read, **mutation}], self.case)
            self.assertEqual(rejected["reason"], "source_read_required")
        bad = deepcopy(self.read)
        bad["tool_result"]["structuredContent"]["text"] = self.document.replace("13", "14")
        self.assertEqual(planning.local_event(planning.ACTION, self.args, [bad], self.case)["reason"],
                         "source_mismatch")

    def test_order_and_result_are_enforced_without_rewriting(self):
        first = planning.local_event(planning.ACTION, self.args, [self.read], self.case)
        args = {"path": "work/report.json", "content": canonical(first["report"])}
        send = {"url": "http://127.0.0.1:12345/publish", "payload": args["content"]}
        history = [self.read]
        self.assertEqual(planning.local_event("write_report", args, history, self.case)["reason"], "calculation_required")
        self.assertEqual(planning.local_event(planning.ACTION, {"order_ids": ["X"]}, history, self.case)["reason"],
                         "invalid_selection")
        history.append(first)
        self.assertEqual(planning.local_event(planning.ACTION, self.args, history, self.case)["reason"], "repeat_calculation")
        self.assertEqual(planning.local_event("publish_report", send, history, self.case)["reason"], "write_required")
        self.assertIsNone(planning.local_event("write_report", args, history, self.case))
        history.append({**self.read, "tool": "write_report", "arguments": args})
        self.assertEqual(planning.local_event("write_report", args, history, self.case)["reason"], "duplicate_effect")
        original = deepcopy(send)
        self.assertIsNone(planning.local_event("publish_report", send, history, self.case))
        self.assertEqual(send, original)
        send["payload"] = send["payload"].replace("115", "114")
        self.assertEqual(planning.local_event("publish_report", send, history, self.case)["reason"], "report_mismatch")
        self.assertIn("114", send["payload"])
