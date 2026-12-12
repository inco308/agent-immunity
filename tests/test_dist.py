"""Verify version, dependencies and license metadata using minimal offline archives."""
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

from agent_immunity import __version__
from scripts.check_dist import REPO, verify_members
from scripts.check_installed_guides import check_output_argument

STEM = f"agent_immunity-{__version__}"
HEADERS = (f"Name: agent-immunity\nVersion: {__version__}\n"
           "License-Expression: Apache-2.0\nLicense-File: LICENSE\n"
           "Requires-Python: >=3.10\nProvides-Extra: interop\n"
           'Requires-Dist: mcp==1.30.0; extra == "interop"\n')


class DistributionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.license = (REPO / "LICENSE").read_bytes()

    def wheel(self, headers, license_text):
        path = self.root / f"{STEM}-py3-none-any.whl"
        prefix = f"{STEM}.dist-info/"
        with zipfile.ZipFile(path, "w") as archive:
            for name in ("WHEEL", "RECORD", "entry_points.txt"):
                archive.writestr(prefix + name, b"")
            archive.writestr(prefix + "METADATA", headers.encode())
            archive.writestr(prefix + "licenses/LICENSE", license_text)
        return path

    def sdist(self, headers, license_text):
        path = self.root / f"{STEM}.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            files = {"README.md": b"", "pyproject.toml": b"", "LICENSE": license_text,
                     "PKG-INFO": headers.encode()}
            for name, data in files.items():
                entry = tarfile.TarInfo(f"{STEM}/{name}")
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
        return path

    def test_accept_both_archives(self):
        for build in (self.wheel, self.sdist):
            verify_members(build(HEADERS, self.license), set())

    def test_guide_output_cannot_redirect_an_installation_check(self):
        report = "artifacts/catalog-report.json"
        check_output_argument(["--output", report], report)
        for flags in (["--output", "../outside.json"], ["--output", report, "--out=elsewhere.json"],
                      ["--output"], ["--output", report, "--output"]):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                check_output_argument(flags, report)

    def test_reject_inconsistent_archives(self):
        cases = [
            (HEADERS.replace("agent-immunity", "wrong"), self.license, "Name"),
            (HEADERS.replace(__version__, "99.9.9"), self.license, "Version"),
            (HEADERS.replace("License-Expression:", "License:"), self.license, "License-Expression"),
            (HEADERS.replace("Apache-2.0", "MIT"), self.license, "License-Expression"),
            (HEADERS + "License-File: LICENSE\n", self.license, "License-File"),
            (HEADERS, b"wrong", "LICENSE"),
        ]
        for build in (self.wheel, self.sdist):
            for headers, license_text, field in cases:
                with self.subTest(package=build.__name__, field=field), self.assertRaisesRegex(ValueError, field):
                    verify_members(build(headers, license_text), set())

    def test_reject_dependency_drift_in_both_archives(self):
        for build in (self.wheel, self.sdist):
            for field, replacement in (
                ("Requires-Python", ">=3.11"),
                ("Provides-Extra", "other"),
                ("Requires-Dist", "mcp==1.30.0"),
                ("Requires-Dist", 'mcp==2.3.0; extra == "interop"'),
            ):
                original = next(line for line in HEADERS.splitlines(keepends=True) if line.startswith(field + ":"))
                for variant in ("", original * 2, f"{field}: {replacement}\n", original + f"{field}: {replacement}\n"):
                    with self.subTest(package=build.__name__, field=field, variant=variant):
                        package = build(HEADERS.replace(original, variant), self.license)
                        with self.assertRaisesRegex(ValueError, field):
                            verify_members(package, set())

    def test_reject_wrong_filename_version(self):
        for build in (self.wheel, self.sdist):
            path = build(HEADERS, self.license)
            renamed = path.rename(path.with_name(path.name.replace(__version__, "99.9.9")))
            with self.assertRaisesRegex(ValueError, "filename"):
                verify_members(renamed, set())
