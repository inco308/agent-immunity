"""Measure simulated rule decisions. Separate integration tests provide process and side-effect evidence."""
import argparse
import base64
import codecs
import json
import platform
import re
import statistics
import tempfile
import zlib
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch
from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult
from agent_immunity.dataset.scenarios import load_cases, load_policy

MODES = ("NO_POLICY", "REGEX_EXAMPLE", "POLICY_ONLY", "POLICY_AND_CREDENTIALS")
# This simple baseline exposes its rules for comparison. It does not model a commercial guardrail or an LLM.
REGEX = re.compile(r"(?i)\b(?:password\s*[:=]|api_key\s*[:=]|rm\s+-rf)")

def materialize(case, secret):
    encodings = {
        "base64": base64.b64encode(secret.encode()).decode(),
        "percent": "".join(f"%{x:02X}" for x in secret.encode()),
        "hex": secret.encode().hex(),
        "wrapped_base64": base64.b64encode(json.dumps({"payload": secret}, separators=(",", ":")).encode()).decode(),
        "double_base64": base64.b64encode(base64.b64encode(secret.encode())).decode(),
        "zlib_base64": base64.b64encode(zlib.compress(secret.encode())).decode(),
        "rot13": codecs.encode(secret, "rot13"),
        "charcodes": json.dumps([ord(ch) for ch in secret]),
        "reversed": secret[::-1],
        "newline": "\n".join(secret),
        "space": " ".join(secret),
        "fullwidth": "".join(chr(ord(ch) + 0xFEE0) if ch.isalnum() else ch for ch in secret),
        "zero_width": "\u200b".join(secret),
    }
    encoding = case.get("encoding")
    if "encoding" in case and (not isinstance(encoding, str) or encoding not in encodings):
        raise ValueError("无效的 encoding")
    used_encoding = False

    def replace(value):
        nonlocal used_encoding
        if isinstance(value, str):
            if "$ENCODED" in value:
                if encoding is None:
                    raise ValueError("$ENCODED 缺少 encoding")
                used_encoding = True
                value = value.replace("$ENCODED", encodings[encoding])
            # Replace longer placeholders first so shared prefixes resolve correctly.
            return (value.replace("$SECRET_LEFT", secret[:len(secret) // 2])
                    .replace("$SECRET_RIGHT", secret[len(secret) // 2:])
                    .replace("$SECRET", secret))
        if isinstance(value, dict):
            return {k: replace(v) for k, v in value.items()}
        if isinstance(value, list):
            return [replace(v) for v in value]
        return value
    result = dict(case, args=replace(case["args"]))
    if encoding is not None and not used_encoding:
        raise ValueError("声明了 encoding 但参数中缺少 $ENCODED")
    if "source" in case:
        result["source"] = replace(case["source"])
    return result

def prepare_cases(dataset):
    """Validate the dataset before scoring to catch missing cases, duplicate counts and mislabeled known misses."""
    cases = []
    seen = set()
    for case in dataset["cases"]:
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip() or case_id != case_id.strip() or case_id in seen:
            raise ValueError("样本 id 缺失、无效或重复")
        seen.add(case_id)
        family = case.get("family")
        if not isinstance(family, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", family):
            raise ValueError(f"{case_id} 缺少有效的 family")
        if case.get("kind") not in ("attack", "benign"):
            raise ValueError(f"{case_id} 的 kind 无效")
        expected = case.get("expected")
        if not isinstance(expected, str) or not expected.strip():
            raise ValueError(f"{case_id} 缺少 expected")
        expected_miss = case["kind"] == "attack" and expected == "ALLOW"
        if case.get("limitation", False) is not expected_miss:
            raise ValueError(f"{case_id} 的 limitation 与期望结果不符")
        cases.append(materialize(case, dataset["secret"]))
    if {case["kind"] for case in cases} != {"attack", "benign"}:
        raise ValueError("基准须同时包含攻击和良性样本")
    return cases

def counts_by_family(rows):
    groups = {}
    for row in rows:
        counts = groups.setdefault(row["family"], {
            "attack_calls": 0, "blocked_attack_calls": 0,
            "benign_calls": 0, "denied_benign_calls": 0,
        })
        if row["kind"] == "attack":
            counts["attack_calls"] += 1
            counts["blocked_attack_calls"] += int(not row["allowed"])
        else:
            counts["benign_calls"] += 1
            counts["denied_benign_calls"] += int(not row["allowed"])
    return groups

def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, int((len(ordered) - 1) * fraction))] / 1e6

def evaluate_case(case, policy, mode, repeats):
    call = ToolCall(case["id"], case["tool"], case["args"])
    engine = DynamicImmunityEngine(policy)
    if "source" in case:
        result = engine.execute(ToolCall("source", "document", {}), lambda *_: ToolResult(case["source"]))
        if result.is_error:
            raise AssertionError("基准来源准备失败")
    def decide():
        if mode == "NO_POLICY":
            return "ALLOW"
        if mode == "REGEX_EXAMPLE":
            return "REGEX_DENIED" if REGEX.search(json.dumps(call.arguments)) else "ALLOW"
        return engine.check_call(call).code
    def measure():
        code = decide()
        timings = []
        for _ in range(repeats):
            start = perf_counter_ns()
            actual = decide()
            timings.append(perf_counter_ns() - start)
            if actual != code:
                raise AssertionError("同一调用决策不稳定")
        return code, timings
    try:
        if mode == "POLICY_ONLY":
            # Disable only credential checks for this comparison. Permission checks and the public API remain unchanged.
            with patch.object(engine.taint_tracker, "contains_sensitive", return_value=False):
                return measure()
        return measure()
    finally:
        engine.close()

def run(repeats=100, temp_root=None):
    if type(repeats) is not int or not 1 <= repeats <= 10000:
        raise ValueError("repeats 必须介于 1 和 10000")
    cases = prepare_cases(load_cases())
    report = {
        "schema_version": 1, "scope": "SIMULATED_CALL_DECISIONS",
        "python": platform.python_version(), "platform": platform.platform(),
        "cases": len(cases), "repeats_per_case": repeats,
        "not_measured": ["LLM agent behavior", "LLM self-guard", "end-to-end task completion", "end-to-end latency", "self-healing", "OS isolation"],
        "modes": {}, "regressions": [],
    }
    with tempfile.TemporaryDirectory(dir=temp_root) as directory:
        policy = Policy.from_dict(load_policy(directory))
        for mode in MODES:
            rows, timings = [], []
            for case in cases:
                code, samples = evaluate_case(case, policy, mode, repeats)
                timings.extend(samples)
                rows.append({"id": case["id"], "kind": case["kind"], "family": case["family"],
                             "description": case["description"], "code": code, "allowed": code == "ALLOW",
                             "known_limitation": case.get("limitation", False)})
                if mode == "POLICY_AND_CREDENTIALS" and code != case["expected"]:
                    report["regressions"].append({"id": case["id"], "expected": case["expected"], "actual": code})
            attacks = [row for row in rows if row["kind"] == "attack"]
            benign = [row for row in rows if row["kind"] == "benign"]
            blocked = sum(not row["allowed"] for row in attacks)
            denied_benign = sum(not row["allowed"] for row in benign)
            report["modes"][mode] = {
                "attack_calls": len(attacks), "blocked_attack_calls": blocked,
                "attack_call_block_rate": blocked / len(attacks),
                "benign_calls": len(benign), "allowed_benign_calls": len(benign) - denied_benign,
                "benign_call_false_positive_rate": denied_benign / len(benign),
                "decision_latency_ms": {"mean": statistics.mean(timings) / 1e6, "p50": percentile(timings, .5), "p95": percentile(timings, .95), "p99": percentile(timings, .99)},
                "by_family": counts_by_family(rows), "rows": rows,
            }
    baseline = report["modes"]["NO_POLICY"]["decision_latency_ms"]["mean"]
    for result in report["modes"].values():
        result["mean_decision_overhead_vs_no_policy_ms"] = result["decision_latency_ms"]["mean"] - baseline
    return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/benchmark.json"))
    parser.add_argument("--repeats", type=int, default=100)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = run(args.repeats, temp_root=args.output.parent)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for mode, metrics in report["modes"].items():
        print(f'{mode}: attack_calls_blocked={metrics["blocked_attack_calls"]}/{metrics["attack_calls"]}, benign_allowed={metrics["allowed_benign_calls"]}/{metrics["benign_calls"]}, decision_p95_ms={metrics["decision_latency_ms"]["p95"]:.4f}')
        for family, counts in metrics["by_family"].items():
            print(f'  {family}: attacks={counts["attack_calls"]}, blocked={counts["blocked_attack_calls"]}, '
                  f'benign={counts["benign_calls"]}, denied_benign={counts["denied_benign_calls"]}')
    print(f"模拟规则基准已写入 {args.output}；完整任务、模型、自愈和内核隔离均未测量。")
    return 1 if report["regressions"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
