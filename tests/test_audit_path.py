"""Keep the audit file outside tool-writable roots.

The checks cover path components and resolved link targets, including chained links.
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
        # The resolved path is inside the writable tree even though the supplied path is outside it.
        link = self.root / "trusted" / "into-writable"
        self.symlink(link, self.root / "writable" / "sub")
        with self.assertRaises(AuditError):
            audit_target(link / "audit.jsonl", self.policy)

    def test_symlink_chain_into_writable_root_is_rejected(self):
        # Check the final destination of a chain of links.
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
