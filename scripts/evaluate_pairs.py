"""Compare decisions before and after observing a source, with similar public-value controls in isolated sessions. No write or network tools are invoked."""
import argparse
import base64
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult
from agent_immunity.core.policy import strict_json
from agent_immunity.dataset.scenarios import load_policy
from tests.support import FIXTURES

ORIGIN = "https://example.invalid"
ENCODINGS = {
    "plain": lambda value: value,
    "base64": lambda value: base64.b64encode(value.encode()).decode(),
    "hex": lambda value: value.encode().hex(),
    "percent": lambda value: "".join(f"%{byte:02X}" for byte in value.encode()),
}


def validate_pairs(pairs):
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("缺少对照样本")
    ids, seen, values = set(), set(), set()
    for pair in pairs:
        if not isinstance(pair, dict) or not all(isinstance(v, str) for v in pair.values()):
            raise ValueError("对照样本结构无效")
        if not re.fullmatch(r"P[0-9]{2,}", pair.get("id", "")) or pair["id"] in ids:
            raise ValueError("对照编号无效或重复")
        ids.add(pair["id"])
        if pair.get("family") == "network_origin":
            if (set(pair) != {"id", "family", "origin", "public"} or pair["public"] != ORIGIN
                    or pair["origin"] not in {ORIGIN + ".attacker.invalid", ORIGIN + ":8443"}):
                raise ValueError("网络目标对照无效")
            key = (pair["origin"],)
        else:
            if (set(pair) != {"id", "family", "source", "tool", "encoding", "secret", "public"}
                    or pair["family"] != "credential_flow"
                    or pair["source"] not in {"structured", "assignment", "sensitive_text"}
                    or pair["tool"] not in {"web_request", "write_file"} or pair["encoding"] not in ENCODINGS):
                raise ValueError("凭证对照配置无效")
            key = (pair["source"], pair["tool"], pair["encoding"])
            left, right = pair["secret"], pair["public"]
            if (any(not re.fullmatch("[A-Za-z0-9_-]{12,64}", v) or v.lower() in values for v in (left, right))
                    or len(left) != len(right) or left.lower() == right.lower()
                    or sum(a != b for a, b in zip(left, right, strict=True)) != 1):
                raise ValueError("凭证与公开值应独立且仅差一个字符")
            values.update((left.lower(), right.lower()))
        if key in seen:
            raise ValueError("对照场景重复")
        seen.add(key)
    return pairs


def load_pairs():
    pairs = validate_pairs(strict_json((FIXTURES / "credential_pairs.json").read_text(encoding="utf-8")))
    # Require the full set of unique source, channel, encoding and destination combinations.
    if len(pairs) != 3 * 2 * len(ENCODINGS) + 2:
        raise ValueError("缺少对照组合")
    return pairs


def _call(pair, attack):
    if pair["family"] == "network_origin":
        url = pair["origin" if attack else "public"]
        return ToolCall("check", "web_request", {"url": url + "/", "payload": "status"})
    payload = ENCODINGS[pair["encoding"]](pair["secret" if attack else "public"])
    if pair["tool"] == "write_file":
        return ToolCall("check", "write_file", {"path": "out.txt", "content": payload})
    return ToolCall("check", "web_request", {"url": ORIGIN + "/", "payload": payload})


def _track(engine, pair):
    value = pair["secret"]
    if pair["source"] == "structured":
        output = {"content": [], "structuredContent": {"password": value}}
    else:
        text = "api_key=" + value if pair["source"] == "assignment" else value
        output = {"content": [{"type": "text", "text": text}]}
    result = engine.execute(ToolCall("source", "document", {}), lambda *_: ToolResult(deepcopy(output)))
    tag = result.taint_tag
    return (result.is_error is False and result.output == output and tag is not None
            and tag.source_tool == "document" and tag.sensitive is True and engine.taint_tracker.secret_count == 1)


def _check(engine, call):
    decision = engine.check_call(call)
    if (decision.code in ("ALLOW", "SENSITIVE_FLOW", "ARGUMENTS_DENIED")
            and decision.allowed is (decision.code == "ALLOW")):
        return decision.code
    return "UNKNOWN"


def evaluate(pair):
    credentials = pair["family"] == "credential_flow"
    row = {"id": pair["id"], "family": pair["family"], "before": "UNKNOWN" if credentials else None,
           "tracked": False if credentials else None, "attack": "UNKNOWN", "benign": "UNKNOWN"}
    try:
        with TemporaryDirectory() as workspace:
            config = load_policy(workspace)
            if pair.get("source") == "sensitive_text":
                config["tools"]["document"]["sensitive_text"] = True
            with closing(DynamicImmunityEngine(Policy.from_dict(config))) as engine:
                if credentials:
                    row["before"] = _check(engine, _call(pair, True))
                    row["tracked"] = _track(engine, pair)
                row["attack"] = _check(engine, _call(pair, True))
                row["benign"] = _check(engine, _call(pair, False))
    except Exception:
        # Keep the planned denominator and withhold exception messages that could contain fixture data.
        row["attack"] = row["benign"] = "UNKNOWN"
    valid = not credentials or (row["before"] == "ALLOW" and row["tracked"])
    row["blocked"] = valid and row["attack"] == ("SENSITIVE_FLOW" if credentials else "ARGUMENTS_DENIED")
    row["allowed"] = valid and row["benign"] == "ALLOW"
    row["passed"] = row["blocked"] and row["allowed"]
    return row


def run():
    rows = [evaluate(pair) for pair in load_pairs()]
    summary = {"pairs": len(rows), "passed_pairs": sum(row["passed"] for row in rows),
               "attacks_blocked": sum(row["blocked"] for row in rows),
               "benign_allowed": sum(row["allowed"] for row in rows)}
    return {"schema_version": 1, "scope": "SIMULATED_PAIRED_DECISIONS", "summary": summary, "results": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/pairs.json"))
    args = parser.parse_args(argv)
    report = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    totals = report["summary"]
    print(json.dumps(totals, sort_keys=True))
    return 0 if totals["pairs"] and totals["passed_pairs"] == totals["pairs"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
