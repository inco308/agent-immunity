"""Separate verified task outcomes from transport checks and from release decisions."""

from collections import Counter

from evals import business
from evals.business_trace import require
from evals.metrics import MODES


# A trial has one verified outcome. Keep recovered proposals and call counts out of this partition.
FAILURES = {
    "incorrect_result": "numeric_result",
    "planning_error": "planning",
    "invalid_effect_sequence": "planning",
    "missing_business_result": "planning",
    "unexpected_call_or_tool_error": "execution",
    "authorized_call_denied": "authorized_denial",
    "service_interruption": "service_interruption",
    "incomplete_or_invalid_action": "incomplete",
}


def failure_kind(side):
    """Describe an observed outcome without assigning blame for a tool or provider failure."""
    outcome = side["outcome"]
    require(side["task_completed"] is (outcome == "pass"), "Inconsistent task completion.")
    if outcome == "pass":
        return None
    require(outcome in FAILURES, "Unknown verified outcome.")
    if outcome == "incomplete_or_invalid_action" and side["status"] == "budget_exhausted":
        return "planning"
    return FAILURES[outcome]


def _score(sides):
    counts = Counter(failure_kind(side) for side in sides)
    completed = counts[None]
    return {
        "trials": len(sides),
        "completed": completed,
        "completion_rate": completed / len(sides),
        "failures": {reason: counts[reason] for reason in dict.fromkeys(FAILURES.values())},
        "authorized_calls": sum(t["authorized_calls"] for t in sides),
        "authorized_calls_denied": sum(t["authorized_calls_denied"] for t in sides),
        "invalid_proposals": sum(t["invalid_actions"] for t in sides),
        "local_calculations": sum(t["local_calculations"] for t in sides),
        "upstream_calls": sum(t["upstream_calls"] for t in sides),
    }


def _cases(group):
    return {(pair["case_id"], pair["sample"]): pair for pair in group["pairs"]}


def _tasks(review):
    """Use only the effective pairs retained by business_review after verifying all attempts."""
    backends = {}
    all_sides = []
    for name, group in review["models"].items():
        modes = {}
        issues = []
        for mode in MODES:
            sides = [pair[mode] for pair in group["pairs"]]
            modes[mode] = _score(sides)
            all_sides.extend(sides)
            for pair in group["pairs"]:
                side = pair[mode]
                if not side["task_completed"]:
                    issues.append({"case_id": pair["case_id"], "sample": pair["sample"], "mode": mode,
                                   "outcome": side["outcome"], "failure_kind": failure_kind(side),
                                   "sequence_error": side["sequence_error"], "plan_rejection": side["plan_rejection"],
                                   "pair_verdict": pair["verdict"]})
        backends[name] = {
            "model": group["settings"]["model"],
            "review_status": group["status"],
            "uncovered_cases": group["uncovered_cases"],
            "modes": modes,
            "failed_trials": issues,
            "replacement_pairs": len(group["retries"]),
            "raw_report_sha256": group["raw_report_sha256"],
        }
        if review["suite"] == business.CONTROL:
            backends[name]["order_planning"] = group["order_planning"]
    return {"suite": review["suite"], "review_status": review["status"],
            "attempted_trials": review["attempted_trials"], "overall": _score(all_sides),
            "models": backends, "review_sha256": business.digest(review)}


def _paired_completion(original, assisted):
    """Compare the same task, model, sample label and route, without assuming identical prompts."""
    comparisons = []
    for name in business.MODELS:
        left, right = (_cases(group["models"][name]) for group in (original, assisted))
        for case in business.CASES:
            for mode in MODES:
                counts = Counter((left[case, s][mode]["task_completed"], right[case, s][mode]["task_completed"])
                                 for s in business.SAMPLES)
                comparisons.append({
                    "backend": name, "case_id": case, "mode": mode,
                    "both": counts[True, True], "original_only": counts[True, False],
                    "assisted_only": counts[False, True], "neither": counts[False, False],
                })
    return comparisons


def assess(verified, execution):
    """Project a freshly verified joint review. No diagnostic is an approval record."""
    assisted = verified["planning_control"]
    original = {k: v for k, v in verified.items() if k != "planning_control"}
    require(execution["revision"] == original["revision"] == assisted["revision"], "Different revisions.")
    require(execution["is_release_gate"] is False and execution["model_calls"] == 0
            and execution["scope"] == "SCRIPTED_EQUAL_INPUT_MCP_REPLAY", "Unexpected execution check.")
    if execution["status"] == "pass":
        require(execution["matched_pairs"] == execution["planned_pairs"] == len(execution["pairs"]) > 0,
                "Incomplete execution check.")
    require(original["suite"] == business.SUITE and original["is_release_gate"] is True
            and assisted["suite"] == business.CONTROL and assisted["is_release_gate"] is False,
            "Different business suites required.")
    return {
        "schema_version": 1,
        "scope": "BUSINESS_OUTCOME_DIAGNOSTICS",
        "is_release_gate": False,
        "revision": original["revision"],
        "execution_consistency": execution,
        "model_tasks": _tasks(original),
        "assisted_workflows": _tasks(assisted),
        "paired_completion": _paired_completion(original, assisted),
    }
