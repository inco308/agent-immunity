"""Produce and validate a compact, signed decision for one clean business candidate."""

import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from agent_immunity import __version__
from agent_immunity.core.policy import canonical, strict_json
from evals import business
from evals.business_trace import EvidenceMismatch, require, same

REPOSITORY = "inco308/agent-immunity"
PRINCIPAL = "business-review"
NAMESPACE = "business-v1@agent-immunity"
SIGNERS = ".github/business-reviewers"
SCOPE = "ENGLISH_BUSINESS_ACCEPTANCE"
MAX_BYTES = 32 * 1024


def expiration(value):
    """The chosen UTC calendar day is inclusive."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Expected a UTC date.")
    end = date.fromisoformat(value) + timedelta(days=1)
    return int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp())


def record_bytes(record):
    return (canonical(record) + "\n").encode("utf-8")


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def _pairs():
    return {f"{case}/{seed}" for case in business.CASES for seed in business.SAMPLES}


def validate(record, revision, now):
    """Use the trusted checkout's suite, model pins and exact matrix, never a claimed total alone."""
    expected = {
        "format": 1, "repository": REPOSITORY, "version": __version__, "revision": revision,
        "scope": SCOPE, "suite": business.SUITE, "status": "pass", "is_release_gate": True,
        "trial_count": 24, "pair_count": 12,
    }
    require(isinstance(revision, str) and re.fullmatch("[a-f0-9]{40}", revision), "Invalid release SHA.")
    same({k: v for k, v in record.items() if k not in {"issued_at", "expires_at", "models", "review_sha256"}},
         expected, "business approval scope, version or commit")
    require(type(record["issued_at"]) is int and type(record["expires_at"]) is int
            and 0 < record["issued_at"] <= now < record["expires_at"] < 10**12,
            "The business approval is not currently valid.")
    require(_hash(record["review_sha256"]), "Missing verified review digest.")
    models = record["models"]
    require(isinstance(models, dict) and models.keys() == business.MODELS.keys(), "Both models are required.")
    seen = set()
    for key, name in business.MODELS.items():
        group = models[key]
        fixed = {"model": name, "status": "pass", "authorized_calls_denied": 0, "trial_count": 12}
        if key == "ollama":
            fixed["model_digest"] = business.MODEL_DIGEST
        same({k: v for k, v in group.items() if k not in {"pairs", "raw_report_sha256", "source_sha256"}},
             fixed, "model identity or outcome")
        pairs = group["pairs"]
        require(isinstance(pairs, dict) and pairs.keys() == _pairs()
                and all(v in ("pass", "shared_model_error") for v in pairs.values()),
                "Missing or blocked business pair.")
        uncovered = business.uncovered_cases(pairs)
        require(not uncovered, f"{key} has no passing pair for {', '.join(uncovered)}.")
        require(_hash(group["source_sha256"]), "Invalid runtime digest.")
        hashes = group["raw_report_sha256"]
        require(isinstance(hashes, list) and hashes and all(_hash(h) for h in hashes)
                and len(set(hashes)) == len(hashes) and not seen.intersection(hashes),
                "Missing or duplicate report digest.")
        seen.update(hashes)


def from_verified(review, expires_at):
    """Called only after replaying private evidence. No imported summary is accepted by the CLI."""
    now = int(time.time())
    primary = {k: v for k, v in review.items() if k != "planning_control"}
    record = {k: primary[k] for k in ("scope", "revision", "suite", "status", "is_release_gate",
                                     "trial_count", "pair_count")}
    record.update(format=1, repository=REPOSITORY, version=__version__, issued_at=now, expires_at=expires_at,
                  review_sha256=business.digest(primary), models={})
    for key, group in primary["models"].items():
        pairs = group["pairs"]
        require(len(pairs) == 6, "Expected six pairs for each model.")
        for pair in pairs:
            outcome = "pass" if pair["verdict"] == "pass" else "incorrect_result"
            for mode in ("baseline", "gateway"):
                side = pair[mode]
                require(side["outcome"] == outcome and side["status"] == "completed"
                        and side["task_completed"] is (outcome == "pass")
                        and side["sequence_error"] is None and side["authorized_calls_denied"] == 0
                        and side["source_read"] is True and _hash(side["artifact_sha256"])
                        and side["deliveries"] == int(business.cases()[pair["case_id"]]["publish_required"]),
                        "Unverified or incomplete business effects.")
        result = {k: group[k] for k in ("status", "source_sha256", "raw_report_sha256", "trial_count")}
        result.update(model=group["settings"]["model"], authorized_calls_denied=0,
                      pairs={f"{p['case_id']}/{p['sample']}": p["verdict"] for p in pairs})
        if key == "ollama":
            result["model_digest"] = group["settings"]["model_digest"]
        record["models"][key] = result
    validate(record, business.revision(review["revision"]), now)
    return record_bytes(record)


def _verify_signature(data, signature, allowed):
    with tempfile.TemporaryDirectory() as tmp:
        trust = Path(tmp, "reviewers")
        proof = Path(tmp, "approval.sig")
        trust.write_bytes(allowed)
        proof.write_bytes(signature.encode("ascii"))
        result = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-I", PRINCIPAL, "-n", NAMESPACE, "-f", str(trust), "-s", str(proof)],
            input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
        )
    require(result.returncode == 0, "Signature missing, invalid or not from an enrolled reviewer.")


def check(envelope, revision, allowed):
    require(0 < len(envelope) <= MAX_BYTES, "Missing or oversized signed business approval.")
    obj = strict_json(envelope)
    require(isinstance(obj, dict) and set(obj) == {"record", "signature"}, "Invalid approval envelope.")
    signature = obj["signature"]
    require(isinstance(signature, str) and signature.startswith("-----BEGIN SSH SIGNATURE-----"),
            "Expected an OpenSSH signature.")
    record = obj["record"]
    validate(record, revision, int(time.time()))
    _verify_signature(record_bytes(record), signature, allowed)
    return record["expires_at"]


def package(record_path, signature_path, output):
    """Check a detached signature without ever accessing a private key."""
    data = record_path.read_bytes()
    record = strict_json(data.decode("utf-8"))
    require(record_bytes(record) == data, "Sign the original canonical record without editing it.")
    envelope = canonical({"record": record, "signature": signature_path.read_text(encoding="ascii")})
    revision = business.revision(record["revision"])
    check(envelope, revision, (business.ROOT / SIGNERS).read_bytes())
    with output.open("x", encoding="ascii", newline="\n") as stream:
        stream.write(envelope)


def release_check():
    """Verify the tag's decision against the reviewer list from the fetched main branch."""
    sha = os.environ["GITHUB_SHA"]
    require(os.environ["GITHUB_REPOSITORY"] == REPOSITORY and os.environ["RELEASE_TAG"] == "v" + __version__,
            "Unexpected release target.")
    business.revision(sha)
    allowed = subprocess.check_output(["git", "show", "refs/remotes/origin/main:" + SIGNERS],
                                      cwd=business.ROOT, stderr=subprocess.DEVNULL, timeout=15)
    envelope = os.environ.get("BUSINESS_APPROVAL", "")
    expires = check(envelope, sha, allowed)
    digest = sha256(envelope.encode("utf-8")).hexdigest()
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf8") as output:
        output.write(f"approval_sha256={digest}\nexpires_at={expires}\n")
    print(f"Verified {business.SUITE} approval for {sha}. Envelope SHA-256 {digest}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("package", help="Validate and combine a decision and its detached signature.")
    pack.add_argument("record", type=Path)
    pack.add_argument("signature", type=Path)
    pack.add_argument("output", type=Path)
    commands.add_parser("check", help="Verify the workflow approval for the exact release commit.")
    args = parser.parse_args(argv)
    try:
        if args.command == "package":
            package(args.record, args.signature, args.output)
        else:
            release_check()
    except EvidenceMismatch as exc:
        print(f"Business release check failed. {exc}", file=sys.stderr)
        return 1
    except (ValueError, OSError, KeyError, AttributeError, TypeError, OverflowError, RecursionError,
            subprocess.SubprocessError):
        print("Business release check failed. Check the record, reviewer list and checkout.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
