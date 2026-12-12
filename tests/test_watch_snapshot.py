"""Check snapshot resource limits, read failures and completeness evidence."""
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_immunity import drill, probe
from tests.support import temporary_directory


class WatchSnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.item = self.root / "data"
        self.item.write_bytes(b"abc")

    def incomplete(self, snap, reason):
        complete = {"files": {}, "truncated": False, "mode": snap["mode"]}
        for side, pair in (("before", (snap, complete)), ("after", (complete, snap))):
            delta = probe.effects(*pair)
            self.assertTrue(delta["truncated"])
            for key in ("created", "modified", "removed"):
                self.assertEqual(delta[key], [])
            self.assertEqual(delta["incomplete"], {side: reason})
            self.assertTrue(drill.check_forbidden_effects([dict(root="test", **delta)], []))

    def test_default_avoids_reading_contents_and_limits_directory_entries(self):
        (self.root / "empty").mkdir()
        with patch.object(probe, "_digest") as digest:
            self.assertFalse(probe.snapshot(self.root, 2)["truncated"])
            self.incomplete(probe.snapshot(self.root, 1), "entry_limit")
            digest.assert_not_called()

    def test_each_limit_is_inclusive_even_with_nested_files(self):
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "second").write_bytes(b"123")
        for single, total in ((2, 6), (3, 5), (3, 6)):
            with (
                patch.object(probe, "MAX_FILE_BYTES", single),
                patch.object(probe, "MAX_SNAPSHOT_BYTES", total),
            ):
                snap = probe.snapshot(self.root, content=True)
                if single == 3 and total == 6:
                    self.assertFalse(snap["truncated"])
                    self.assertEqual(len(snap["files"]), 2)
                else:
                    self.incomplete(snap, "byte_limit")

    def test_metadata_only_changes_still_count_with_hashing(self):
        before = probe.snapshot(self.root, content=True)
        old = self.item.stat()
        os.utime(self.item, ns=(old.st_atime_ns, old.st_mtime_ns - 5000000000))
        delta = probe.effects(before, probe.snapshot(self.root, content=True))
        self.assertFalse(delta["truncated"])
        self.assertEqual(delta["modified"], ["data"])
        with self.assertRaises(probe.ProbeError):
            probe.effects(before, probe.snapshot(self.root))

    def test_contradictory_and_unknown_modes_cannot_pass(self):
        entry = {"root": "w", "created": [], "removed": [], "modified": [], "truncated": False}
        self.assertFalse(drill.check_forbidden_effects([entry], ["data"]))
        for extra in ({"mode": "other"}, {"mode": "sha256", "incomplete": {"after": "io_error"}}):
            self.assertTrue(drill.check_forbidden_effects([{**entry, **extra}], ["data"]))

    def test_io_failure_and_unstable_file(self):
        for target in ("os.scandir", "agent_immunity.probe._open_file"):
            with patch(target, side_effect=PermissionError):
                self.incomplete(probe.snapshot(self.root, content=True), "io_error")
        with patch("os.fstat", return_value=self.root.stat()):
            self.incomplete(probe.snapshot(self.root, content=True), "changed_during_scan")

    def test_links_and_special_files_are_never_opened(self):
        for reason, info in (
            ("link", SimpleNamespace(st_mode=stat.S_IFLNK)),
            ("link", SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)),
            ("special_file", SimpleNamespace(st_mode=stat.S_IFIFO)),
        ):
            root_info = self.root.lstat()
            with (
                patch.object(Path, "lstat", side_effect=[root_info, root_info, info]),
                patch.object(probe, "_open_file") as opened,
            ):
                self.incomplete(probe.snapshot(self.root, content=True), reason)
                opened.assert_not_called()
            with patch.object(Path, "lstat", return_value=info), self.assertRaises(probe.ProbeError):
                probe.snapshot(self.root, content=True)
