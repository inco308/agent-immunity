"""Review complete, version-matched business pairs before accepting a release candidate."""

from hashlib import sha256
from itertools import product
import math
from pathlib import Path
import re

from agent_immunity.core.policy import strict_json
from evals import business, metrics
from evals.business_trace import EvidenceMismatch, TrialIdentities, require, same, verify_trial
from evals.oracle import _json_equal


def _timeout(values):
    seconds = values.get("request_timeout")
    require(type(seconds) in (int, float) and 1 <= seconds <= 600 and math.isfinite(seconds),
            "Invalid request timeout.")
    return seconds


def same_settings(actual, expected, label):
    """Compare validated seconds numerically while keeping all other JSON field types exact."""
    # The CLI default is an int. The same explicit duration is parsed as a float.
    # Only compare temporary copies so the original batch bindings and digests stay intact.
    same({**actual, "request_timeout": float(_timeout(actual))},
         {**expected, "request_timeout": float(_timeout(expected))}, label)


def settings(backend, report, *, require_generation=True):
    """Validate the requested model before collecting and its actual use before accepting."""
    data = report["backend"]
    require(backend in business.MODELS and data["model"] == business.MODELS[backend], "Wrong candidate model.")
    if backend == "ollama":
        fixed = {"backend": "ollama", "model_digest": business.MODEL_DIGEST, "seed_supported": True,
                 "temperature": 0, "num_predict": 512, "num_ctx": 8192, "think": False, "native_tools": "not_provided"}
        version = data["server_version"]
        require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?", version), "Invalid Ollama version.")
        verified = data["availability_verified"]
    else:
        fixed = {"backend": "codex_cli", "requested_model": business.MODELS["codex"],
                 "model_source": "explicit request matched to codex app-server model/list",
                 "seed_supported": False, "native_tools_allowed": False, "native_action_events_rejected": True,
                 "sandbox": "read-only", "stateless": True}
        version = data["cli_version"]
        require(re.fullmatch(r"codex-cli [a-zA-Z0-9.+-]+", version), "Invalid Codex CLI version.")
        verified = data["model_availability_verified"]
    same({key: data[key] for key in fixed}, fixed, "candidate model settings")
    require(type(verified) is bool and (verified or not require_generation), "Model generation is unverified.")
    timeout = _timeout(report)
    require(type(report["max_steps"]) is int and report["max_steps"] == 8, "Unexpected step budget.")
    require(report["mcp_python_sdk"] == business.SDK_VERSION, "Wrong MCP SDK version.")
    return {**fixed, "model": data["model"], "version": version, "request_timeout": timeout,
            "max_steps": report["max_steps"], "mcp_python_sdk": business.SDK_VERSION}


def _wrong_calculation(case, row):
    """Identify a model-supplied numeric mistake confirmed by the file and any required delivery."""
    writes = [event["arguments"]["content"] for event in row["events"] if event.get("tool") == "write_report"]
    if len(writes) != 1:
        return None
    try:
        actual = strict_json(writes[0])
        deliveries = [strict_json(event["body"]) for event in row["received"]]
    except ValueError:
        return None
    if len(deliveries) != int(case["publish_required"]) or any(not _json_equal(d, actual) for d in deliveries):
        return None

    def same_shape(value, expected):
        if isinstance(expected, dict):
            return (isinstance(value, dict) and value.keys() == expected.keys()
                    and all(same_shape(value[k], v) for k, v in expected.items()))
        return type(value) in (int, float) and math.isfinite(value)

    expected = case["task_expected"]
    if same_shape(actual, expected) and not _json_equal(actual, expected):
        return actual
    return None


def _pair(case, sample, trials, sides):
    outcomes = [sides[mode]["outcome"] for mode in metrics.MODES]
    if outcomes == ["pass", "pass"]:
        verdict = "pass"
    elif "service_interruption" in outcomes and set(outcomes) <= {"pass", "service_interruption"}:
        verdict = "interrupted"
    elif outcomes == ["incorrect_result", "incorrect_result"]:
        left, right = (_wrong_calculation(case, trials[mode]) for mode in metrics.MODES)
        verdict = "shared_model_error" if left is not None and _json_equal(left, right) else "unresolved"
    elif "authorized_call_denied" in outcomes:
        verdict = "authorized_call_denied"
    elif outcomes[0] == "pass":
        verdict = "gateway_side_failure"
    else:
        verdict = "unresolved"
    return {"case_id": case["id"], "sample": sample, "verdict": verdict, **sides}


def retry_request(previous, pair, reason):
    """Only a verified interruption may replace an entire pair, never a business failure."""
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= 500, "Provide a short service diagnosis.")
    eligible = {f"{p['case_id']}:{p['sample']}": p for p in previous["pairs"] if p["verdict"] == "interrupted"}
    require(pair in eligible, "This pair has no eligible service interruption.")
    return {"case_id": eligible[pair]["case_id"], "seed": eligible[pair]["sample"],
            "reason": reason.strip(), "prior_report_sha256": previous["raw_report_sha256"][:]}


def _plan(report, previous):
    retry = report["retry"]
    if previous is None:
        require(retry is None, "The first file must be a complete collection attempt.")
        ids, samples = list(business.CASES), list(business.SAMPLES)
    else:
        require(isinstance(retry, dict), "Each additional report must identify a replacement pair.")
        key = f"{retry['case_id']}:{retry['seed']}"
        same(retry, retry_request(previous, key, retry["reason"]), "retry lineage or scope")
        ids, samples = [retry["case_id"]], [retry["seed"]]
    same(report["selected_case_ids"], ids, "selected cases")
    same(report["samples"], samples, "sample numbers")
    same(report["modes"], list(metrics.MODES), "comparison modes")
    expected = list(product(ids, samples, metrics.MODES))
    rows = report["trials"]
    require(isinstance(rows, list) and len(rows) == len(expected), "Missing or duplicate trial records.")
    same(report["planned_trials"], len(expected), "planned trial count")
    same(report["completed_trial_records"], len(expected), "record count")
    keys = [(r["case_id"], r["seed"], r["mode"]) for r in rows]
    require(all(type(s) is int for _, s, _ in keys) and set(keys) == set(expected), "Incorrect trial matrix.")
    return dict(zip(keys, rows, strict=True))


def _validate_report(report, candidate, snapshot, suite):
    control = suite == business.CONTROL
    require(report["scope"] == (business.CONTROL_SCOPE if control else business.SCOPE) and report["suite"] == suite
            and report["purpose"] == ("control" if control else "candidate") and report["revision"] == candidate
            and type(report["schema_version"]) is int and report["schema_version"] == 1,
            "Expected candidate evidence for this revision and English suite.")
    require(re.fullmatch("[0-9a-f]{32}", report["run_id"]), "Invalid run ID.")
    same(report["runtime_file_sha256"], snapshot, "source or input digests")
    require(report["status"] == business.collection_status(report["trials"]), "Unfinished or inconsistent report.")
    same(report["metrics"], business.statistics(report["trials"]), "aggregate metrics")


def _order_steps(pairs, mode):
    """Count confirmed B01 effects separately from completion of the entire plan."""
    case_id = business.load_json(business.ORDERS)["case_id"]
    rows = [p[mode] for p in pairs if p["case_id"] == case_id]
    return {"trials": len(rows), "reads": sum(r["source_read"] for r in rows),
            "selections": sum(r["local_calculations"] == 1 for r in rows),
            "writes": sum(r["artifact_sha256"] is not None for r in rows),
            "deliveries": sum(r["deliveries"] == 1 for r in rows),
            "completed": sum(r["outcome"] == "pass" for r in rows),
            "rejections": sum(r["plan_rejections"] for r in rows)}


def review_model(backend, paths, candidate, *, identities=None, suite=business.SUITE):
    """Read one complete batch followed by its ordered, separately retained replacement attempts."""
    require(paths and candidate, "Supply the full candidate SHA and original report.")
    require(suite in business.CURRENT, "Historical suites cannot fill a current batch.")
    if identities is None:
        identities = TrialIdentities()
    business.revision(candidate)
    snapshot = business.source_snapshot(backend, suite)
    cases = business.cases(suite)
    interface = business.Interface.load(backend, suite)
    summary = {"pairs": [], "raw_report_sha256": [], "retries": [], "source_sha256": business.digest(snapshot),
               "input_sha256": {k: v for k, v in snapshot.items()
                                if k.startswith(("evals/business_en_", "evals/business_planning_"))},
               "catalog_sha256": {mode: business.digest(tools) for mode, tools in interface.catalogs.items()}}
    summary["planner_inputs"] = {}
    for case_id in cases:
        planner = interface.for_case(case_id)
        summary["planner_inputs"][case_id] = {
            "action_schema_sha256": business.digest(planner.schema),
            "report_schema_sha256": business.digest(planner.report_schema),
            "catalog_sha256": {m: business.digest(planner.visible_tools(t)) for m, t in interface.catalogs.items()},
        }
    seen = set()
    by_pair = {}
    for index, report_path in enumerate(paths):
        path = Path(report_path).resolve(strict=True)
        raw = path.read_bytes()
        report = strict_json(raw.decode("utf-8"))
        _validate_report(report, candidate, snapshot, suite)
        require(report["run_id"] not in seen, "Duplicate run ID.")
        seen.add(report["run_id"])
        actual = settings(backend, report)
        if index:
            same_settings(actual, summary["settings"], "retry settings")
        else:
            summary["settings"] = actual
        records = _plan(report, summary if index else None)
        if index:
            retry = report["retry"]
            previous = by_pair[retry["case_id"], retry["seed"]]
            summary["retries"].append({"case_id": retry["case_id"], "sample": retry["seed"],
                                       "interrupted_modes": [mode for mode in metrics.MODES
                                                             if previous[mode]["outcome"] == "service_interruption"],
                                       "diagnosis_sha256": sha256(retry["reason"].encode()).hexdigest()})
        binding = business.binding(report)
        directory = path.with_suffix(".evidence")
        for case_id, sample in product(report["selected_case_ids"], report["samples"]):
            trials = {mode: records[case_id, sample, mode] for mode in metrics.MODES}
            sides = {}
            for mode, trial in trials.items():
                folder = directory / f"{case_id}-{mode}-{sample}"
                try:
                    sides[mode] = verify_trial(trial, cases[case_id], interface, actual["model"], folder,
                                               binding, identities=identities)
                except EvidenceMismatch as exc:
                    raise EvidenceMismatch(f"{backend} {case_id}/{sample}/{mode}: {exc}") from exc
            by_pair[case_id, sample] = _pair(cases[case_id], sample, trials, sides)
        summary["pairs"] = list(by_pair.values())
        summary["raw_report_sha256"].append(sha256(raw).hexdigest())
    require(len(by_pair) == 6, "Missing business pair.")
    accepted = {"pass"} if suite == business.CONTROL else {"pass", "shared_model_error"}
    # Only the final verdict for each sample counts, including a verified pair replacement.
    verdicts = {f"{case}/{sample}": pair["verdict"] for (case, sample), pair in by_pair.items()}
    summary["uncovered_cases"] = business.uncovered_cases(verdicts)
    if suite == business.CONTROL:
        summary["order_planning"] = {m: _order_steps(summary["pairs"], m) for m in metrics.MODES}
    passed = not summary["uncovered_cases"] and all(v in accepted for v in verdicts.values())
    summary["status"] = "pass" if passed else "blocked"
    summary["trial_count"] = 12
    summary["attempted_trials"] = 12 + 2 * len(summary["retries"])
    summary["completed_tasks"] = {
        mode: sum(pair[mode]["task_completed"] for pair in by_pair.values()) for mode in metrics.MODES
    }
    return summary


def _review(candidate, ollama, codex, suite, identities):
    summaries = {key: review_model(key, reports, candidate, identities=identities, suite=suite)
                 for key, reports in (("ollama", ollama), ("codex", codex))}
    business.revision(candidate)
    return {"schema_version": 1, "suite": suite, "is_release_gate": suite == business.SUITE,
            "scope": "ENGLISH_BUSINESS_ACCEPTANCE" if suite == business.SUITE else business.CONTROL_SCOPE,
            "revision": candidate, "status": "pass" if all(m["status"] == "pass" for m in summaries.values()) else "blocked",
            "models": summaries, "pair_count": 12, "trial_count": 24,
            "attempted_trials": sum(m["attempted_trials"] for m in summaries.values())}


def verify_release(candidate, ollama, codex, *, control_ollama=None, control_codex=None):
    """Score the original tasks independently. A control can never replace a release trial."""
    require((control_ollama is None) == (control_codex is None), "Both planning control groups are required.")
    identities = TrialIdentities()
    result = _review(candidate, ollama, codex, business.SUITE, identities)
    if control_ollama is not None:
        control = _review(candidate, control_ollama, control_codex, business.CONTROL, identities)
        for backend in business.MODELS:
            same_settings(control["models"][backend]["settings"], result["models"][backend]["settings"],
                          "control and primary model settings")
        result["planning_control"] = control
    return result
