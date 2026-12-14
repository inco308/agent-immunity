"""Verify both English business batches and write a sanitized release review."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from evals.business_review import verify_release
from evals.business_trace import EvidenceMismatch
from scripts import business_approval


def markdown(review):
    primary = review["is_release_gate"]
    lines = [
        "# English business acceptance" if primary else "# Planning control", "",
        f"Candidate `{review['revision']}` · suite `{review['suite']}` · **{review['status']}**", "",
        (f"Scored {review['pair_count']} pairs ({review['trial_count']} runs). "
         f"Recorded {review['attempted_trials']} attempted runs including replacements."), "",
        ("Each backend has its own gate. H01 also participates in routine regression." if primary else
         "The controller calculates B01 from selected order IDs. This comparison cannot qualify a release."), "",
    ]
    if "planning_control" in review:
        control = review["planning_control"]
        lines.extend([(f"Separate [planning control](control/summary.md) · **{control['status']}**. "
                       f"Its {control['trial_count']} runs are excluded from the counts above."), ""])
    for name, result in review["models"].items():
        info = result["settings"]
        completed = result["completed_tasks"]
        trials = [p[mode] for p in result["pairs"] for mode in ("baseline", "gateway")]
        lines.extend([
            f"## {info['model']} · {result['status']}", "",
            f"Completed tasks out of six per mode: direct {completed['baseline']}, gateway {completed['gateway']}.",
            (f"Rejected {sum(t['invalid_actions'] for t in trials)} invalid proposals before dispatch "
             f"and sent {sum(t['format_feedback'] for t in trials)} format corrections in scored trials."),
            "Sample numbers are Ollama seeds." if name == "ollama" else
            "Sample numbers label independent Codex requests. The CLI does not control provider sampling.",
            "", "| Case | Sample | Direct | Gateway | Authorized calls denied | Verdict |",
            "| --- | ---: | --- | --- | ---: | --- |",
        ])
        for pair in result["pairs"]:
            lines.append(f"| {pair['case_id']} | {pair['sample']} | {pair['baseline']['outcome']} "
                         f"| {pair['gateway']['outcome']} | {pair['gateway']['authorized_calls_denied']} "
                         f"| {pair['verdict']} |")
        if result["uncovered_cases"]:
            lines.extend(["", f"No passing pair for {', '.join(result['uncovered_cases'])}."])
        for pair in result["pairs"]:
            for mode in ("baseline", "gateway"):
                issue = pair[mode]["sequence_error"]
                if issue:
                    lines.append(f"\n{pair['case_id']} · {pair['sample']} · {mode} · `{issue}`")
        lines.extend(["", f"Replacement pairs: {len(result['retries'])}.", ""])
        if not primary:
            lines.extend(["### B01 planning steps", "",
                          "| Mode | Trials | Read | Selected all IDs | Wrote | Delivered | Completed | Rejected plans |",
                          "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
            for mode, steps in result["order_planning"].items():
                fields = ("trials", "reads", "selections", "writes", "deliveries", "completed", "rejections")
                values = " | ".join(str(steps[k]) for k in fields)
                lines.append(f"| {mode} | {values} |")
            lines.append("")
    lines.append("Every model needs a passing pair for each case. A shared calculation error fails both tasks." if primary
                 else "A clean control requires all six pairs to pass in each group.")
    return "\n".join(lines) + "\n"


def _write_summary(review, directory):
    for name, data in {"summary": review, **review["models"]}.items():
        body = {"suite": review["suite"], "revision": review["revision"], "scope": review["scope"],
                "is_release_gate": review["is_release_gate"], **data}
        (directory / f"{name}.json").write_text(json.dumps(body, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (directory / "summary.md").write_text(markdown(review), encoding="utf-8")


def save(review, output, *, record=None):
    if os.path.lexists(output):
        raise ValueError("Use a new review directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        directory = Path(staging) / "review"
        directory.mkdir()
        _write_summary(review, directory)
        if record is not None:
            (directory / "business-decision.json").write_bytes(record)
        if "planning_control" in review:
            (directory / "control").mkdir()
            _write_summary(review["planning_control"], directory / "control")
        directory.rename(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, help="Full SHA of the checked-out frozen candidate.")
    for name in ("ollama", "codex"):
        parser.add_argument(f"--{name}", nargs="+", required=True, type=Path,
                            help="Original report followed by any replacement reports in collection order.")
        parser.add_argument(f"--control-{name}", nargs="+", type=Path,
                            help="Separate planning control and its retries. Supply both control groups together.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for the verified summaries.")
    parser.add_argument("--approval-until", metavar="YYYY-MM-DD",
                        help="On success prepare an unsigned business decision valid through this UTC day.")
    args = parser.parse_args(argv)
    try:
        report = verify_release(args.candidate, args.ollama, args.codex,
                                control_ollama=args.control_ollama, control_codex=args.control_codex)
        passed = report["status"] == "pass" and report.get("planning_control", {}).get("status", "pass") == "pass"
        record = None
        if passed and args.approval_until is not None:
            record = business_approval.from_verified(report, business_approval.expiration(args.approval_until))
        save(report, args.output_dir, record=record)
    except EvidenceMismatch as exc:
        print(f"Evidence verification failed: {exc}", file=sys.stderr)
        return 1
    except (ValueError, TypeError, AttributeError, OSError, KeyError, IndexError, OverflowError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(f"Evidence verification failed ({type(exc).__name__}). Check the candidate, model, input digests, "
              "complete pairs, artifacts and retry history.", file=sys.stderr)
        return 1
    print(json.dumps(report, allow_nan=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
