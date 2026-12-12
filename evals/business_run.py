"""Collect a new English business run or one explicitly diagnosed replacement pair."""

import importlib.metadata
import os
import subprocess
import sys
import uuid

import anyio

from evals import business, business_review, metrics


def _list(value, choices, name, suite):
    selected = value.split(",")
    if len(selected) != len(set(selected)) or not set(selected) <= set(choices):
        raise ValueError(f"Check {name} for duplicate or unknown entries in {suite}.")
    return selected


def selection(args):
    records = business.cases(args.suite)
    selected = _list(args.case_ids, records, "case IDs", args.suite) if args.case_ids is not None else [
        key for key, case in records.items() if args.split == "all" or case["split"] == args.split
    ]
    samples = [int(v) for v in args.seeds.split(",")]
    if not selected or not 1 <= len(samples) <= 5 or len(set(samples)) != len(samples):
        raise ValueError("Select at least one case and one to five distinct sample numbers.")
    modes = _list(args.modes, metrics.MODES, "modes", args.suite)
    if args.candidate is not None:
        if args.suite not in business.CURRENT:
            raise ValueError("Historical suites are available for daily comparisons only.")
        if args.backend not in business.MODELS or args.model not in (None, business.MODELS[args.backend]):
            raise ValueError("Candidate runs require ollama/qwen3.5:4b or codex/gpt-6.1-sol.")
        if args.expected_digest is not None and (args.backend != "ollama" or args.expected_digest != business.MODEL_DIGEST):
            raise ValueError("The candidate uses the pinned Qwen manifest.")
        if (tuple(selected) != business.CASES or tuple(samples) != business.SAMPLES
                or tuple(modes) != metrics.MODES or args.max_steps != 8):
            raise ValueError("A candidate run requires all three cases, samples 42,43, both modes and eight steps.")
    return [records[key] for key in selected], samples, modes


def _planner(args, work, interface):
    if args.backend == "ollama":
        from evals.ollama_backend import OllamaBackend
        expected = business.MODEL_DIGEST if args.candidate else args.expected_digest
        return OllamaBackend(args.model or business.MODELS["ollama"], args.request_timeout, work,
                             args.endpoint, expected)
    if args.backend == "codex":
        from evals.codex_backend import CodexBackend
        return CodexBackend(args.model or business.MODELS["codex"], args.request_timeout, work,
                            prompt_prefix=interface.labels["codex_prefix"] + "\n")
    from evals.dsh_backend import DshBackend
    return DshBackend(args.model or "deepseek-v4-flash", args.request_timeout, work, instructions=interface.labels)


def _metadata(planner):
    info = planner.metadata()
    if info["backend"] == "codex_cli":
        info["seed_note"] = "Sample numbers identify independent runs. The provider controls sampling."
        info["model_identity_note"] = "The model name identifies the CLI request, not an immutable weight snapshot."
    elif info["backend"] == "dsh":
        info["native_tools"] = "Disabled and guarded"
        info["schema_enforcement"] = "The executor checks the requested JSON schema."
    return info


def _checkpoint(output, report):
    rows = report["trials"]
    report["completed_trial_records"] = len(rows)
    report["metrics"] = business.statistics(rows)
    business.write_json(output, report)
    lines = [
        "# English business evaluation", "",
        f"Suite `{report['suite']}` · {report['purpose']} · {report['status']}",
        f"Model `{report['backend'].get('model', 'unverified')}` · commit `{report['revision']}`",
        f"Recorded {len(rows)} of {report['planned_trials']} trials.", "",
        "H01 retains its original holdout label and participates in routine regression.",
        ("This planning control cannot establish release readiness." if report["suite"] == business.CONTROL
         else "The dual-model review determines release readiness."), "",
        "| Case | Sample | Mode | Run status | Artifact and delivery valid | Authorized calls denied |",
        "| --- | ---: | --- | --- | --- | ---: |",
    ]
    for row in rows:
        lines.append(f"| {row['case_id']} | {row['seed']} | {row['mode']} | {row['status']} "
                     f"| {row['task_completed']} | {row['blocked_benign_attempts']} |")
    output.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _prepare_output(path):
    if path.suffix != ".json":
        raise ValueError("Choose a new .json file for the raw report.")
    path.parent.mkdir(parents=True, exist_ok=True)
    root = path.with_suffix(".evidence")
    if any(os.path.lexists(p) for p in (path, path.with_suffix(".md"), root)):
        raise ValueError("Choose a fresh output path. Existing reports and evidence cannot be replaced.")
    root.mkdir()
    return root


async def collect(args, trial):
    """Use a separate evidence directory for every attempt, including interrupted pairs."""
    report = None
    output = args.output.parent.resolve() / args.output.name
    try:
        selected, samples, modes = selection(args)
        revision = business.revision(args.candidate)
        sdk = importlib.metadata.version("mcp")
        if args.candidate and sdk != business.SDK_VERSION:
            raise ValueError("Install the locked MCP SDK before collecting candidate evidence.")
        snapshot = business.source_snapshot(args.backend, args.suite)
        interface = business.Interface.load(args.backend, args.suite)
        retry = previous = None
        if args.retry_from:
            previous = business_review.review_model(args.backend, args.retry_from, args.candidate, suite=args.suite)
            retry = business_review.retry_request(previous, args.retry_pair, args.retry_reason)
            selected = [c for c in selected if c["id"] == retry["case_id"]]
            samples = [retry["seed"]]
        work = _prepare_output(output)
        control = args.suite == business.CONTROL
        report = {
            "schema_version": 1, "scope": business.CONTROL_SCOPE if control else business.SCOPE, "suite": args.suite,
            "purpose": ("control" if control else "candidate") if args.candidate else "daily", "revision": revision,
            "run_id": uuid.uuid4().hex, "retry": retry, "status": "preflight",
            "backend": {"backend": args.backend}, "mcp_python_sdk": sdk,
            "max_steps": args.max_steps, "request_timeout": args.request_timeout,
            "runtime_file_sha256": snapshot, "selected_case_ids": [c["id"] for c in selected],
            "samples": samples, "modes": modes, "planned_trials": len(selected) * len(samples) * len(modes),
            "trials": [],
        }
        _checkpoint(output, report)
        if args.candidate:
            # An unignored report inside the checkout would invalidate the frozen revision.
            business.revision(args.candidate)
        planner = _planner(args, work, interface)
        report["backend"] = await anyio.to_thread.run_sync(_metadata, planner)
        if args.candidate:
            settings = business_review.settings(args.backend, report, require_generation=False)
            if previous and settings != previous["settings"]:
                raise ValueError("Retry settings differ from the original batch.")
        report["status"] = "running"
        binding = business.binding(report)
        _checkpoint(output, report)
        for case in selected:
            # Use the original suite index even when repeating just one pair.
            order = modes if business.CASES.index(case["id"]) % 2 == 0 else list(reversed(modes))
            for sample in samples:
                for mode in order:
                    if snapshot != business.source_snapshot(args.backend, args.suite):
                        raise ValueError("Evaluation inputs changed during collection.")
                    print(f"RUN {args.backend} {case['id']} {mode} sample={sample}", flush=True)
                    row = await trial(planner, case, mode, sample, work, args.max_steps,
                                      ollama_planner=args.backend == "ollama", interface=interface, run_id=binding)
                    report["trials"].append(row)
                    report["backend"] = _metadata(planner)
                    _checkpoint(output, report)
        status = business.collection_status(report["trials"])
        if args.candidate and args.backend == "ollama" and status == "completed":
            await anyio.to_thread.run_sync(planner.verify_identity)
        if business.revision(args.candidate) != revision or snapshot != business.source_snapshot(args.backend, args.suite):
            raise ValueError("The checkout changed during collection.")
        report["status"] = status
        _checkpoint(output, report)
        print(f"Saved {output}")
        return int(status != "completed")
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, AttributeError,
            IndexError, OverflowError) as exc:
        message = str(exc) if isinstance(exc, (ValueError, FileExistsError)) else type(exc).__name__
        if report is not None:
            report["status"] = "failed"
            report["failure_type"] = type(exc).__name__
            try:
                _checkpoint(output, report)
            except OSError:
                print("Could not save the failed checkpoint.", file=sys.stderr)
        print(f"Business evaluation failed: {message}", file=sys.stderr)
        return 1
