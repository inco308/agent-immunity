"""Bind observations to the policy and visible tools in their respective sessions."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest

from agent_immunity import Policy, __version__, doctor, drill, evidence
from tests.support import temporary_directory

FIXTURES = Path(__file__).parent / "fixtures" / "upgrade"
POLICY = FIXTURES / "policy.json"
CATALOG = FIXTURES / "catalog-2025.9.25.json"
CANDIDATE = FIXTURES / "policy-synthetic-locale.json"
UPGRADED = FIXTURES / "catalog-synthetic-strictened.json"


def document(policy_path=POLICY, catalog_path=CATALOG):
    policy = Policy.load(policy_path) if policy_path else None
    return {
        "schema_version": 1, "scope": "UPSTREAM_OBSERVATIONS",
        "upstream": {"proxied": policy is not None, "mcp_sdk": "1.30.0"},
        "calls": [{"id": "convert", "tool": "convert_time", "decision": "PASS", "arguments": {"a": 1},
                   "is_error": False, "shape": {"text": "string"}, "text": "ok", "json": None, "structured": None}],
        "evidence": {
            "version": 1, "agent_immunity": __version__, "protocol_version": "2025-06-18",
            "server_name": "clock", "server_version": "1",
            "catalog_sha256": evidence.catalog_digest(doctor.read_catalog(catalog_path), policy),
            "policy_sha256": evidence.policy_digest(policy) if policy else None,
        },
    }


class DrillProvenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, data, side="new"):
        path = self.root / f"{side}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def evaluate(self, data, **kwargs):
        return drill.run(POLICY, CATALOG, CATALOG, new_observations=self.write(data), **kwargs)

    def test_language_changes_diagnostics_but_preserves_observed_values(self):
        paths = []
        for side, value in (("old", "样本  甲"), ("new", "样本  乙")):
            data = document()
            data["evidence"]["server_name"] = "上游工具"
            data["calls"][0]["structured"] = {"状态": value}
            paths.append(self.write(data, side))
        options = ["--policy", str(POLICY), "--old-catalog", str(CATALOG), "--new-catalog", str(CATALOG),
                   "--old-observations", str(paths[0]), "--new-observations", str(paths[1]), "--require-evidence", "--json"]
        for prefix, message in (([], "The value at this result path changed."),
                                (["--lang", "zh"], "同一字段的取值发生变化。")):
            with self.subTest(prefix=prefix), redirect_stdout(StringIO()) as output:
                self.assertEqual(drill.main([*prefix, *options]), 2)
                report = json.loads(output.getvalue())
            change, = report["changes"]
            self.assertEqual(change["message"], message)
            self.assertEqual((change["kind"], change["source"], change["path"], change["before"], change["after"]),
                             ("VALUE_CHANGED", "structured", "状态", "样本  甲", "样本  乙"))
            for binding in report["observations"]["evidence"].values():
                self.assertEqual((binding["status"], binding["server_name"]), ("matched", "上游工具"))

    def test_strict_cli_checks_matching_proxy_and_legacy_document(self):
        data = document()
        for bound, code, status in ((True, 0, "matched"), (False, 1, "missing")):
            if not bound:
                del data["evidence"]
                self.assertEqual(self.evaluate(data)["status"], "pass")
            with self.subTest(bound=bound), redirect_stdout(StringIO()) as output:
                actual = drill.main(["--policy", str(POLICY), "--old-catalog", str(CATALOG),
                                     "--new-catalog", str(CATALOG), "--new-observations", str(self.write(data)),
                                     "--require-evidence", "--json"])
                self.assertEqual(actual, code)
                report = json.loads(output.getvalue())
                self.assertEqual(report["observations"]["evidence"]["new"]["status"], status)

    def test_no_observation_is_not_a_strict_pass(self):
        with self.assertRaises(ValueError):
            drill.run(POLICY, CATALOG, CATALOG, require_evidence=True)

    def test_strict_candidate_checks_both_sides_and_preserves_review(self):
        old, new = document(), document(CANDIDATE, UPGRADED)
        for previous, current, status in (
            (old, new, "review"), (old, old, "error"), (new, new, "error"),
            ({key: value for key, value in old.items() if key != "evidence"}, new, "error"),
            (document(None), new, "error"),
        ):
            with self.subTest(status=status):
                report = drill.run(POLICY, CATALOG, UPGRADED, self.write(previous, "old"), self.write(current),
                                   candidate_policy=CANDIDATE, require_evidence=True)
                self.assertEqual(report["status"], status)
                if status == "review":
                    for side in ("old", "new"):
                        self.assertEqual(report["observations"]["evidence"][side]["status"], "matched")

    def test_declared_evidence_mismatches_fail_even_without_strict_mode(self):
        for key in ("catalog_sha256", "policy_sha256"):
            with self.subTest(key=key):
                data = document()
                data["evidence"][key] = "0" * 64
                report = self.evaluate(data)
                self.assertEqual(report["status"], "error")
                self.assertEqual(report["observations"]["evidence"]["new"]["status"], "mismatch")

    def test_malformed_evidence_cannot_fall_back_to_legacy(self):
        for section, field, value in (
            ("upstream", "proxied", 1), ("upstream", "proxied", "false"),
            ("evidence", "version", True), ("evidence", "version", 2),
            ("evidence", "server_name", " "), ("evidence", "server_version", None),
            ("evidence", "protocol_version", "other"), ("evidence", "protocol_version", []), ("evidence", "agent_immunity", ""),
            ("evidence", "catalog_sha256", "xyz"), ("evidence", "policy_sha256", None),
        ):
            with self.subTest(field=field, value=value):
                data = document()
                data[section][field] = value
                self.assertEqual(self.evaluate(data)["status"], "error")
        self.assertEqual(self.evaluate({**document(), "evidence": None})["status"], "error")

    def test_direct_must_match_full_catalog_including_hidden_tools(self):
        data = document(None)
        del data["calls"][0]["decision"]
        data["evidence"]["catalog_sha256"] = document()["evidence"]["catalog_sha256"]
        report = self.evaluate(data)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["observations"]["evidence"]["new"]["status"], "mismatch")

    def test_direct_catalog_cannot_validate_policy_or_decisions(self):
        data = document(None)
        del data["calls"][0]["decision"]
        self.assertEqual(self.evaluate(data)["status"], "pass")
        self.assertEqual(self.evaluate(data, require_evidence=True)["status"], "error")
        data["calls"][0]["decision"] = "PASS"
        expectations = {"ignore": [], "expect": [{"id": "convert", "decision": "PASS"}]}
        self.assertEqual(self.evaluate(data, expectations=expectations)["status"], "error")
        data["evidence"]["policy_sha256"] = evidence.policy_digest(Policy.load(POLICY))
        self.assertEqual(self.evaluate(data)["status"], "error")

    def test_calls_require_complete_evidence(self):
        for key in ("decision", "arguments", "tool", "shape", "is_error", "text", "json", "structured"):
            with self.subTest(key=key):
                data = document()
                del data["calls"][0][key]
                self.assertEqual(self.evaluate(data, require_evidence=True)["status"], "error")
        data = document()
        data["calls"][0]["shape"] = 1
        with self.assertRaisesRegex(ValueError, "shape"):
            self.evaluate(data, require_evidence=True)

    def test_same_id_requires_same_tool_arguments_and_order(self):
        old = document()
        old["calls"].append({**old["calls"][0], "id": "next"})
        for change, status in (({"tool": "other"}, "error"), ({"arguments": {"a": True}}, "error"),
                               ({"arguments": {"a": 1.0}}, "pass"), (None, "error")):
            with self.subTest(change=change):
                new = document()
                new["calls"].append(old["calls"][1])
                if change is None:
                    new["calls"].reverse()
                else:
                    new["calls"][0].update(change)
                report = self.evaluate(new, old_observations=self.write(old, "old"), require_evidence=True)
                self.assertEqual(report["status"], status)
