"""Observe actual changes to temporary files through the CLI, replacing only the SDK and upstream calls."""
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from agent_immunity import drill, probe
from tests.support import temporary_directory


class WatchCliTests(unittest.TestCase):
    def setUp(self):
        directory = temporary_directory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        calls = root / "calls.json"
        calls.write_text('{"version":1,"calls":[{"id":"x","tool":"update"}]}', encoding="utf-8")
        self.output = root / "observations.json"
        self.args = ["--calls", str(calls), "--output", str(self.output)]
        self.roots = [root / "first", root / "second"]
        for item in self.roots:
            item.mkdir()

    def test_content_requires_a_watch_directory(self):
        with (
            patch.object(probe, "_run") as run,
            redirect_stderr(StringIO()) as errors,
            self.assertRaises(SystemExit) as exit_info,
        ):
            probe.main([*self.args, "--watch-content", "--", "fake"])
        self.assertEqual(exit_info.exception.code, 2)
        self.assertIn("--watch", errors.getvalue().splitlines()[-1].replace("--watch-content", ""))
        run.assert_not_called()
        self.assertFalse(self.output.exists())

    def collect(self, *options):
        before, after = b"sample-before", b"sample-after!"
        args = [*self.args, *options]
        for item in self.roots:
            args.extend(["--watch", str(item)])
            (item / "demo.txt").write_bytes(before)

        def update(*_args):
            for item in self.roots:
                path = item / "demo.txt"
                old = path.stat()
                path.write_bytes(after)
                os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
                current = path.stat()
                self.assertEqual((current.st_size, current.st_mtime_ns), (old.st_size, old.st_mtime_ns))
            return [{"id": "x", "tool": "update", "decision": "PASS"}]

        with (
            patch.dict(sys.modules, {"anyio": object()}),
            patch.object(probe, "version", return_value="1.30.0"),
            patch.object(probe, "_run", side_effect=update) as run,
        ):
            self.assertEqual(probe.main([*args, "--", "fake"]), 0)
        run.assert_called_once()
        raw = self.output.read_text(encoding="utf-8")
        for value in (before, after):
            self.assertNotIn(value.decode(), raw)
            self.assertNotIn(sha256(value).hexdigest(), raw.lower())
        effects = drill.load_observation_document(self.output)["effects"]
        self.assertCountEqual([item["root"] for item in effects], [str(root) for root in self.roots])
        for entry in effects:
            self.assertFalse(entry["truncated"])
        return effects

    def test_content_detects_same_size_and_timestamp_in_each_root(self):
        effects = self.collect("--watch-content")
        for entry in effects:
            self.assertEqual(entry["mode"], "sha256")
            self.assertEqual(entry["modified"], ["demo.txt"])
        failures = drill.check_forbidden_effects(effects, ["demo.txt"])
        self.assertCountEqual([(item["root"], item["kind"]) for item in failures],
                              [(str(root), "modified") for root in self.roots])

    def test_default_uses_metadata_only(self):
        effects = self.collect()
        for entry in effects:
            self.assertEqual(entry["mode"], "metadata")
            self.assertEqual(entry["modified"], [])
        self.assertEqual(drill.check_forbidden_effects(effects, ["demo.txt"]), [])
