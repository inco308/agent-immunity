"""独立实验只消费调用者提供的依赖，不参与网关判定。"""
import unittest

from agent_immunity.core.agent_runtime import CausalActionDAG


class ExplicitGraphTests(unittest.TestCase):
    def test_explicit_dag_prunes_only_dependents(self):
        dag = CausalActionDAG()
        dag.add_node("source")
        dag.add_node("blocked", ["source"])
        dag.add_node("dependent", ["blocked"])
        dag.add_node("normal", ["source"])
        self.assertEqual(dag.prune({"blocked"}, ["dependent", "normal"]), ["normal"])
        with self.assertRaises(ValueError):
            dag.add_node("future", ["missing"])
