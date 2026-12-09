"""审计路径不得经过工具可写根目录。

工具能写进某个根目录，就能把该目录下的组件换成链接，把审计文件重定向到别处，
截断或伪造日志。只判字面路径不够：链接可以放在可写树之外、指向可写树之内。
"""
import unittest
from pathlib import Path

from agent_immunity import Policy
from agent_immunity.audit import AuditError, audit_target
from tests.support import temporary_directory


def policy_with_writable(root, writable):
    return Policy.from_dict({
        "version": 1,
        "workspace": str(root),
        "tools": {
            "write_file": {
                "capabilities": ["write"],
                "parameters": {"path": "string", "content": "string"},
                "path_fields": ["path"],
                "roots": [writable],
            }
        },
    })


class AuditPathTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        (self.root / "writable").mkdir()
        (self.root / "writable" / "sub").mkdir()
        (self.root / "trusted").mkdir()
        self.policy = policy_with_writable(self.root, "writable")

    def symlink(self, link, target):
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不支持创建符号链接")

    def test_path_outside_writable_roots_is_accepted(self):
        target = self.root / "trusted" / "audit.jsonl"
        self.assertEqual(audit_target(target, self.policy), target)

    def test_file_inside_writable_root_is_rejected(self):
        with self.assertRaises(AuditError):
            audit_target(self.root / "writable" / "audit.jsonl", self.policy)

    def test_missing_ancestor_inside_writable_root_is_rejected(self):
        with self.assertRaises(AuditError):
            audit_target(self.root / "writable" / "nested" / "deep" / "audit.jsonl", self.policy)

    def test_symlink_outside_writable_pointing_inside_is_rejected(self):
        # 字面路径不在可写树内，只有解析后的真实路径在——只判字面路径会漏掉这一条。
        link = self.root / "trusted" / "into-writable"
        self.symlink(link, self.root / "writable" / "sub")
        with self.assertRaises(AuditError):
            audit_target(link / "audit.jsonl", self.policy)

    def test_symlink_chain_into_writable_root_is_rejected(self):
        # 链式链接：逐层回溯才能发现终点落在可写树内。
        first = self.root / "trusted" / "first"
        second = self.root / "trusted" / "second"
        self.symlink(second, self.root / "writable" / "sub")
        self.symlink(first, second)
        with self.assertRaises(AuditError):
            audit_target(first / "audit.jsonl", self.policy)

    def test_policy_without_writable_tools_accepts_any_path(self):
        policy = Policy.from_dict({"version": 1, "workspace": str(self.root), "tools": {}})
        target = self.root / "writable" / "audit.jsonl"
        self.assertEqual(audit_target(target, policy), target)


if __name__ == "__main__":
    unittest.main()
