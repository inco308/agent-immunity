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


def markdown(review):
    lines = [
        "# English business acceptance", "",
        f"Candidate `{review['revision']}` · suite `{review['suite']}` · **{review['status']}**", "",
        (f"Scored {review['pair_count']} pairs ({review['trial_count']} runs). "
         f"Recorded {review['attempted_trials']} attempted runs including replacements."), "",
        "Each backend has its own gate. H01 also participates in routine regression.", "",
    ]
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
        lines.extend(["", f"Replacement pairs: {len(result['retries'])}.", ""])
    lines.append("A shared model calculation error counts as a failed task in both modes.")
    return "\n".join(lines) + "\n"


def save(review, output):
    if os.path.lexists(output):
        raise ValueError("Use a new review directory.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        directory = Path(staging) / "review"
        directory.mkdir()
        for name, data in {"summary": review, **review["models"]}.items():
            body = {"suite": review["suite"], "revision": review["revision"], **data}
            (directory / f"{name}.json").write_text(json.dumps(body, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        (directory / "summary.md").write_text(markdown(review), encoding="utf-8")
        directory.rename(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, help="Full SHA of the checked-out frozen candidate.")
    for name in ("ollama", "codex"):
        parser.add_argument(f"--{name}", nargs="+", required=True, type=Path,
                            help="Original report followed by any replacement reports in collection order.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for the verified summaries.")
    args = parser.parse_args(argv)
    try:
        report = verify_release(args.candidate, args.ollama, args.codex)
        save(report, args.output_dir)
    except EvidenceMismatch as exc:
        print(f"Evidence verification failed: {exc}", file=sys.stderr)
        return 1
    except (ValueError, TypeError, AttributeError, OSError, KeyError, IndexError, OverflowError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(f"Evidence verification failed ({type(exc).__name__}). Check the candidate, model, input digests, "
              "complete pairs, artifacts and retry history.", file=sys.stderr)
        return 1
    print(json.dumps(report, allow_nan=False))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
