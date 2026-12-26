"""Exercise the release record with synthetic outcomes and disposable local signing keys."""

from contextlib import redirect_stderr
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

from agent_immunity.core.policy import canonical
from evals import business
from scripts import business_approval as approval
from tests.support import temporary_directory


SHA = "a" * 40
NOW = 1800000000


def passing_review():
    def group(key):
        settings = {"model": business.MODELS[key]}
        if key == "ollama":
            settings["model_digest"] = business.MODEL_DIGEST
        pairs = []
        for case in business.CASES:
            for sample in business.SAMPLES:
                shared = key == "ollama" and case == "B01" and sample == 42
                side = dict(status="completed", outcome="incorrect_result" if shared else "pass",
                            sequence_error=None, task_completed=not shared, authorized_calls_denied=0,
                            source_read=True, artifact_sha256="b" * 64, deliveries=int(case == "B01"))
                pairs.append(dict(case_id=case, sample=sample, baseline=side, gateway=dict(side),
                                  verdict="shared_model_error" if shared else "pass"))
        return {"settings": settings, "pairs": pairs, "status": "pass", "trial_count": 12,
                "source_sha256": "e" * 64, "raw_report_sha256": [business.digest(key)]}
    return dict(revision=SHA, suite=business.SUITE, scope=approval.SCOPE, is_release_gate=True, status="pass",
                trial_count=24, pair_count=12, models={k: group(k) for k in business.MODELS})


def decision(report=None, now=NOW):
    with patch.object(approval.time, "time", return_value=now), patch.object(business, "revision", return_value=SHA):
        return approval.from_verified(report or passing_review(), now + 3600)


class DecisionTests(unittest.TestCase):
    def test_every_model_and_case_needs_a_passing_pair_in_the_record(self):
        record = json.loads(decision())
        for key in business.MODELS:
            for case in business.CASES:
                with self.subTest(model=key, case=case):
                    changed = deepcopy(record)
                    pairs = changed["models"][key]["pairs"]
                    for sample in business.SAMPLES:
                        pairs[f"{case}/{sample}"] = "shared_model_error"
                    with self.assertRaisesRegex(ValueError, f"{key}.*{case}"):
                        approval.validate(changed, SHA, NOW)
                    for sample in business.SAMPLES:
                        with_one_pass = deepcopy(changed)
                        with_one_pass["models"][key]["pairs"][f"{case}/{sample}"] = "pass"
                        approval.validate(with_one_pass, SHA, NOW)

    def test_encountering_only_shared_errors_cannot_produce_a_decision(self):
        report = passing_review()
        for group in report["models"].values():
            for pair in group["pairs"]:
                pair["verdict"] = "shared_model_error"
                for mode in ("baseline", "gateway"):
                    pair[mode].update(outcome="incorrect_result", task_completed=False)
        with self.assertRaisesRegex(ValueError, "B01.*B02.*H01"):
            decision(report)

    def test_only_original_pairs_and_their_digests_are_in_the_record(self):
        review = passing_review()
        record = json.loads(decision(review))
        self.assertEqual(record["review_sha256"], business.digest(review))
        review["planning_control"] = {"unused": "private"}
        self.assertEqual(decision(review), approval.record_bytes(record))
        self.assertEqual(record["models"]["ollama"]["pairs"]["B01/42"], "shared_model_error")
        self.assertEqual(set(record["models"]), {"ollama", "codex"})
        self.assertNotIn("private", str(record))

    def test_inconsistent_or_incomplete_success_cannot_be_encoded(self):
        for change in ({"sequence_error": "duplicate_write"}, {"status": "model_error"}, {"source_read": False},
                       {"outcome": "invalid_effect_sequence"}, {"authorized_calls_denied": 1},
                       {"artifact_sha256": None}, {"deliveries": 2}):
            review = passing_review()
            review["models"]["codex"]["pairs"][0]["gateway"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                decision(review)
        bad = passing_review()
        bad["models"]["codex"]["pairs"][-1]["sample"] = 42
        with self.assertRaises(ValueError):
            decision(bad)

    def test_strict_scope_expiry_and_model_checks(self):
        record = json.loads(decision())
        for change in ({"revision": "c" * 40}, {"version": "0.0.1"}, {"repository": "untrusted/example"},
                       {"status": "blocked"}, {"scope": "ENGLISH_PLANNING_CONTROL"}, {"is_release_gate": 1},
                       {"suite": "business-planning-v1"}, {"suite": "business-en-v2"}, {"issued_at": NOW + 1},
                       {"expires_at": NOW}, {"issued_at": True}, {"trial_count": 24.0}, {"pair_count": 11},
                       {"models": {}}, {"unexpected": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                approval.validate({**record, **change}, SHA, NOW)
        for change in ({"model": "unapproved"}, {"model_digest": "b" * 64}, {"status": "blocked"},
                       {"pairs": {}}, {"raw_report_sha256": []}, {"authorized_calls_denied": True},
                       {"raw_report_sha256": record["models"]["codex"]["raw_report_sha256"]}):
            wrong = deepcopy(record)
            wrong["models"]["ollama"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                approval.validate(wrong, SHA, NOW)
        self.assertEqual(approval.expiration("2028-02-29"), approval.expiration("2028-02-28") + 86400)
        for date in ("", "20280101", "2027-02-29", "2028-01-01T12:00"):
            with self.assertRaises(ValueError):
                approval.expiration(date)

    def test_missing_or_invalid_workflow_input_fails_without_revealing_it(self):
        with self.assertRaisesRegex(ValueError, "oversized"):
            approval.check("x" * (approval.MAX_BYTES + 1), SHA, b"")
        for raw in ("", "invalid-private-data", "{", '{"record":1,"record":2}'):
            with patch.dict(os.environ, {"GITHUB_SHA": SHA, "GITHUB_REPOSITORY": approval.REPOSITORY,
                                         "RELEASE_TAG": "v" + approval.__version__, "BUSINESS_APPROVAL": raw}), \
                    patch.object(business, "revision", return_value=SHA), \
                    patch.object(subprocess, "check_output", return_value=b""), redirect_stderr(StringIO()) as errors:
                self.assertEqual(approval.main(["check"]), 1)
                self.assertNotIn("invalid-private-data", errors.getvalue())


@unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH signing tools unavailable")
class SignedDecisionTests(unittest.TestCase):
    def setUp(self):
        tmp = temporary_directory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = self.root / "fixture"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "unit-test", "-f", str(self.key)],
                       check=True, timeout=15, capture_output=True)
        public = self.key.with_suffix(".pub").read_text(encoding="ascii").strip()
        self.allowed = f'{approval.PRINCIPAL} namespaces="{approval.NAMESPACE}" {public}\n'.encode()
        self.data = decision(now=int(time.time()))

    def sign(self, data, namespace=approval.NAMESPACE):
        return subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(self.key), "-n", namespace],
                              input=data, check=True, timeout=15, capture_output=True).stdout.decode("ascii")

    def test_valid_signature_rechecked_against_main_and_exact_workflow(self):
        signers = self.root / ".github" / "business-reviewers"
        signers.parent.mkdir()
        signers.write_bytes(self.allowed)
        record = self.root / "decision.json"
        signature = self.root / "decision.sig"
        package = self.root / "approval.json"
        record.write_bytes(self.data)
        signature.write_text(self.sign(self.data), encoding="ascii")
        with patch.object(business, "ROOT", self.root), patch.object(business, "revision", return_value=SHA):
            self.assertEqual(approval.main(["package", str(record), str(signature), str(package)]), 0)
        envelope = package.read_text(encoding="ascii")
        output = self.root / "outputs"
        env = {"BUSINESS_APPROVAL": envelope, "GITHUB_SHA": SHA, "RELEASE_TAG": "v" + approval.__version__,
               "GITHUB_REPOSITORY": approval.REPOSITORY, "GITHUB_OUTPUT": str(output)}
        with patch.dict(os.environ, env), patch.object(business, "revision", return_value=SHA) as revision, \
                patch.object(subprocess, "check_output", return_value=self.allowed) as trust:
            self.assertEqual(approval.main(["check"]), 0)
            revision.assert_called_once_with(SHA)
            self.assertIn("refs/remotes/origin/main:.github/business-reviewers", trust.call_args.args[0])
        self.assertEqual(output.read_text().splitlines(), [
            "approval_sha256=" + sha256(envelope.encode()).hexdigest(),
            "expires_at=" + str(json.loads(self.data)["expires_at"]),
        ])
        for change in ({"GITHUB_SHA": "c" * 40}, {"RELEASE_TAG": "v1.0.0"}, {"GITHUB_REPOSITORY": "fork/project"}):
            with patch.dict(os.environ, {**env, **change}), patch.object(business, "revision", return_value=SHA), \
                    patch.object(subprocess, "check_output", return_value=self.allowed), redirect_stderr(StringIO()):
                self.assertEqual(approval.main(["check"]), 1)

    def test_wrong_signer_namespace_payload_and_signed_block_are_rejected(self):
        now = int(time.time())
        record = json.loads(self.data)
        proof = self.sign(self.data)
        def envelope(obj, signature):
            return canonical({"record": obj, "signature": signature})
        wrong = deepcopy(record)
        wrong["models"]["ollama"]["pairs"]["B01/42"] = "unresolved"
        uncovered = deepcopy(record)
        uncovered["models"]["ollama"]["pairs"]["B01/43"] = "shared_model_error"
        for blob, trust in (
            (envelope(record, proof), b"# No reviewers\n"),
            (envelope(record, proof), self.allowed.replace(b"business-review ", b"other ")),
            (envelope(record, self.sign(self.data, "unrelated")), self.allowed),
            (envelope({**record, "review_sha256": "9" * 64}, proof), self.allowed),
            (envelope(wrong, self.sign(approval.record_bytes(wrong))), self.allowed),
            (envelope(uncovered, self.sign(approval.record_bytes(uncovered))), self.allowed),
        ):
            with self.assertRaises(ValueError):
                approval.check(blob, SHA, trust)
        with self.assertRaises(ValueError):
            approval.check(envelope(record, proof), SHA, self.allowed.replace(b"ed25519", b"unknown"))
        with patch.object(approval.time, "time", return_value=now + 4000), self.assertRaises(ValueError):
            approval.check(envelope(record, proof), SHA, self.allowed)
