"""Compare fresh equal-input MCP execution, original model tasks and assisted workflows."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from evals import business, business_outcomes, business_review
from evals.business_trace import EvidenceMismatch, require


def _tasks(section, title):
    overall = section["overall"]
    lines = [
        f"## {title}", "",
        (f"Suite `{section['suite']}` · review **{section['review_status']}**. "
         f"Completed {overall['completed']}/{overall['trials']} scored tasks "
         f"({overall['completion_rate']:.1%}). Recorded {section['attempted_trials']} attempts."), "",
        ("| Model | Mode | Completed | Wrong result | Planning | Execution | Denied tasks "
         "| Interruptions | Incomplete | Authorized calls denied |"),
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    issues = []
    for group in section["models"].values():
        if group["uncovered_cases"]:
            issues.append(f"- {group['model']} has no passing pair for {', '.join(group['uncovered_cases'])}.")
        for mode, score in group["modes"].items():
            failures = score["failures"]
            denials = "n/a"
            if mode == "gateway" and score["authorized_calls"]:
                denials = f"{score['authorized_calls_denied']}/{score['authorized_calls']}"
            lines.append(
                f"| {group['model']} | {mode} | {score['completed']}/{score['trials']} "
                f"| {failures['numeric_result']} | {failures['planning']} | {failures['execution']} "
                f"| {failures['authorized_denial']} | {failures['service_interruption']} "
                f"| {failures['incomplete']} | {denials} |"
            )
        for issue in group["failed_trials"]:
            reason = issue["sequence_error"] or issue["plan_rejection"]
            detail = f" ({reason})" if reason else ""
            issues.append(f"- {group['model']} · {issue['case_id']}/{issue['sample']} · "
                          f"{issue['mode']} · `{issue['outcome']}`{detail} · pair `{issue['pair_verdict']}`")
    if issues:
        lines.extend(["", "Failed tasks", "", *issues])
    return lines


def markdown(report):
    execution = report["execution_consistency"]
    assisted = report["assisted_workflows"]
    orders = [row for row in report["paired_completion"] if row["case_id"] == "B01"]
    total = len(orders) * len(business.SAMPLES)
    original_ok = sum(r["both"] + r["original_only"] for r in orders)
    assisted_ok = sum(r["both"] + r["assisted_only"] for r in orders)
    lines = [
        "# Business diagnostics", "",
        f"Commit `{report['revision']}`. This report cannot authorize a release.", "",
        "## Gateway execution consistency", "",
    ]
    if execution["status"] == "pass":
        lines.append(f"**Pass** · {execution['matched_pairs']}/{execution['planned_pairs']} matching pairs, "
                     f"{execution['calls_per_side']} authorized upstream calls per side. "
                     f"Both modes preserved deliberately wrong totals in {execution['incorrect_totals_preserved']} pairs.")
    else:
        lines.append("**Failed** · equal-input checks did not finish successfully. No consistency claim.")
    lines.extend([
        "The replay uses fixed calls and no model. Its pairs are excluded from both task counts.", "",
        ("Baseline means direct. Only the last column counts calls. A shared wrong numeric result "
         "costs both modes a task even if the original pair is accepted."), "",
        *_tasks(report["model_tasks"], "Original model tasks"), "",
        *_tasks(assisted, "Workflows with trusted order arithmetic"), "",
        "### B01 order workflow", "",
        (f"Completed {original_ok}/{total} original order tasks and {assisted_ok}/{total} assisted order tasks. "
         "Only B01 uses the local calculator. Its calculations are excluded from upstream calls."), "",
        "| Model | Mode | Trials | Read | Selected all IDs | Wrote | Delivered | Completed | Rejected plans |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for group in assisted["models"].values():
        for mode, steps in group["order_planning"].items():
            fields = ("trials", "reads", "selections", "writes", "deliveries", "completed", "rejections")
            lines.append(f"| {group['model']} | {mode} | " + " | ".join(str(steps[k]) for k in fields) + " |")
    lines.extend([
        "", "## Paired task completion", "",
        ("Matched by case, model, sample and mode. B01 instructions differ. "
         "Codex sample numbers identify independent requests."), "",
        "| Model | Case | Mode | Both | Original only | Assisted only | Neither |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ])
    for row in report["paired_completion"]:
        model = assisted["models"][row["backend"]]["model"]
        lines.append(f"| {model} | {row['case_id']} | {row['mode']} | {row['both']} | "
                     f"{row['original_only']} | {row['assisted_only']} | {row['neither']} |")
    return "\n".join(lines) + "\n"


def save(report, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "assessment"
        stage.mkdir()
        (stage / "assessment.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        (stage / "assessment.md").write_text(markdown(report), encoding="utf-8")
        require(not os.path.lexists(output), "Use a new diagnostic directory.")
        stage.rename(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--candidate", required=True, help="Full SHA of the clean checkout used for collection.")
    for prefix in ("", "control-"):
        for backend in business.MODELS:
            parser.add_argument(f"--{prefix}{backend}", type=Path, nargs="+", required=True,
                                help="Raw batch and any paired replacements in collection order.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for JSON and Markdown.")
    args = parser.parse_args(argv)
    try:
        require(not os.path.lexists(args.output_dir), "Use a new diagnostic directory.")
        verified = business_review.verify_release(args.candidate, args.ollama, args.codex,
                                                   control_ollama=args.control_ollama, control_codex=args.control_codex)
        from interop import check_equal_inputs

        execution = check_equal_inputs.check()
        report = business_outcomes.assess(verified, execution)
        files = (Path(__file__), Path(business_outcomes.__file__), Path(check_equal_inputs.__file__),
                 check_equal_inputs.FIXTURES)
        report["diagnostic_sha256"] = {path.name: sha256(path.read_bytes()).hexdigest() for path in files}
        business.revision(args.candidate)
        save(report, args.output_dir)
    except ImportError:
        print("Install the locked SDK from interop/requirements.lock.", file=sys.stderr)
        return 1
    except EvidenceMismatch as exc:
        print(f"Diagnostic verification failed: {exc}", file=sys.stderr)
        return 1
    except (ValueError, TypeError, AttributeError, OSError, KeyError, IndexError, OverflowError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(f"Diagnostic verification failed ({type(exc).__name__}). Check the clean checkout, raw reports, "
              "evidence directories and output path.", file=sys.stderr)
        return 1
    print(json.dumps(report, allow_nan=False))
    return int(execution["status"] != "pass" or verified["status"] != "pass"
               or verified["planning_control"]["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
