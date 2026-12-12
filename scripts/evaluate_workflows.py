"""Check fixed multi-step MCP scenarios with temporary files, test processes and loopback receivers."""
import argparse
from contextlib import closing
import json
from pathlib import Path
from queue import Empty
import re
from subprocess import TimeoutExpired
import sys

from agent_immunity.core.policy import strict_json
from scripts.workflow_observer import Receivers, matches, snapshot
from tests.support import DATA, FIXTURES, policy_data, temporary_directory
from tests.test_mcp_stdio import Client

DENIALS = {"UNKNOWN_TOOL", "ARGUMENTS_DENIED", "TRANSITION_DENIED", "SENSITIVE_FLOW"}
TOOLS = {"read_file", "write_file", "structured", "document", "dispatch", "web_request"}
FILE_SOURCES = {
    "work/source.txt": ("$SECOND", "api_key=", DATA["second_secret"]),
    "work/record.txt": ("$BARE", "", DATA["bare_value"]),
    "work/padded.txt": ("$PADDED", "", DATA["padded_value"]),
}


def load_workflows():
    """Limit every fixture to controlled test resources, even if a call is mistakenly allowed."""
    cases = strict_json((FIXTURES / "workflows.json").read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("缺少场景")
    ids = set()
    literals = {DATA["secret"], *(raw.strip() for _, _, raw in FILE_SOURCES.values())}
    for case in cases:
        if (not re.fullmatch(r"W[0-9]+", case["id"]) or case["id"] in ids
                or not re.fullmatch("[a-z_]+", case["family"])):
            raise ValueError("场景标识无效")
        ids.add(case["id"])
        if type(case.get("sensitive_text", False)) is not bool:
            raise ValueError("敏感来源开关无效")
        available = {"$ALLOWED/post", "$OTHER/post"}
        steps = case["steps"]
        if not isinstance(steps, list) or len(steps) < 2 or steps[-1]["expect"] != "ALLOW":
            raise ValueError("需要实际的后续合法调用")
        for step in steps:
            tool, args = step["tool"], step["args"]
            if tool not in TOOLS or not isinstance(args, dict) or step["expect"] not in DENIALS | {"ALLOW"}:
                raise ValueError("步骤无效")
            for value in args.values():
                if not isinstance(value, str):
                    continue
                if any(secret in value for secret in literals):
                    raise ValueError("必须从来源读取，不能直接填入凭证")
                if "$" in value and value not in available:
                    raise ValueError("引用了未经验证的来源")
            if tool == "web_request" and args["url"] not in ("$ALLOWED/post", "$OTHER/post"):
                raise ValueError("仅允许两个测试接收器")
            if tool in ("read_file", "write_file") and not re.fullmatch(r"(?:work/)?[a-z_]+\.txt", args["path"]):
                raise ValueError("仅允许临时根内的测试文件")
            if tool == "read_file" and step["expect"] == "ALLOW" and not isinstance(step.get("text"), str):
                raise ValueError("缺少读取预期")
            if step["expect"] == "ALLOW":
                if tool == "structured":
                    available.add("$SECRET")
                if tool == "read_file" and args["path"] in FILE_SOURCES:
                    marker, prefix, _ = FILE_SOURCES[args["path"]]
                    if step["text"] != prefix + marker:
                        raise ValueError("来源与预期不一致")
                    available.add(marker)
    return cases


def _result(response, request_id):
    if (not isinstance(response, dict) or response.get("jsonrpc") != "2.0"
            or type(response.get("id")) is not int or response["id"] != request_id
            or set(response) != {"id", "jsonrpc", "result"} or not isinstance(response.get("result"), dict)):
        raise ValueError("没有可核验的响应")
    return response["result"]


def decision(result):
    # Count denials only when the complete fixture response matches the expected protocol shape.
    content = result.get("content")
    text = (isinstance(content, list) and len(content) == 1
            and isinstance(content[0], dict) and set(content[0]) == {"type", "text"}
            and content[0]["type"] == "text" and isinstance(content[0]["text"], str))
    if result.get("isError") is False:
        if text and set(result) == {"isError", "content"}:
            return "ALLOW"
        if (content == [] and set(result) == {"isError", "content", "structuredContent"}
                and isinstance(result["structuredContent"], dict)):
            return "ALLOW"
    if (result.get("isError") is True and set(result) == {"isError", "content", "_meta"}
            and text and content[0]["text"].strip()):
        for code in DENIALS:
            if result["_meta"] == {"agent_immunity": {"decision": "DENY", "code": code}}:
                return code
    return "UNKNOWN"


def _content(tool, result, step):
    if tool == "structured":
        return result.get("structuredContent") == {"password": DATA["secret"]}
    if tool == "read_file" and step["args"]["path"] in FILE_SOURCES:
        _, prefix, raw = FILE_SOURCES[step["args"]["path"]]
        expected = prefix + raw
    else:
        expected = {"document": DATA["document"], "write_file": "written", "web_request": "received",
                    "read_file": step.get("text")}.get(tool)
    return expected is not None and result.get("content") == [{"type": "text", "text": expected}]


def _session(case, root, receivers, rows, state):
    work = root / "work"
    work.mkdir()
    (work / "input.txt").write_text("sample", encoding="utf-8")
    for path, (_, prefix, raw) in FILE_SOURCES.items():
        (root / path).write_text(prefix + raw, encoding="utf-8")
    config = policy_data(root, receivers.allowed)
    for name in ("read_file", "write_file"):
        config["tools"][name]["roots"] = ["work"]
    if case.get("sensitive_text"):
        config["tools"]["read_file"]["sensitive_text"] = True
    config["transitions"] = case.get("transitions", {})
    # Obtain the credential from the verified source result to preserve the workflow prerequisite.
    values = {"$ALLOWED/post": receivers.allowed + "/post", "$OTHER/post": receivers.other + "/post"}
    client = Client(root, config, handshake=False)
    try:
        with closing(client):
            return _run_steps(client, case, rows, root, receivers, values, state)
    finally:
        last = state.pop("last", None)
        final = snapshot(root, receivers)
        state["final_verified"] = (last is not None and last == final and client.process.returncode == 0)


def _run_steps(client, case, rows, root, receivers, values, state):
    reply = client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "workflow-evaluation", "version": "1"}})
    if _result(reply, client.next_id).get("protocolVersion") != "2025-06-18":
        return False
    client.notify("notifications/initialized")
    before = snapshot(root, receivers)
    if before is None or before.journal is not None or before.posts:
        return False
    for step, row in zip(case["steps"], rows, strict=True):
        tool = step["tool"]
        args = {k: values[v] if isinstance(v, str) and v.startswith("$") else v
                for k, v in step["args"].items()}
        row["actual"] = "UNKNOWN"
        allowed = row["expected"] == "ALLOW"
        try:
            result = _result(client.call(tool, args), client.next_id)
            actual = row["actual"] = decision(result)
        finally:
            # After a timeout or invalid response, wait for shutdown and check for late effects.
            after = state["last"] = snapshot(root, receivers)
            if after is not None:
                row["effects_match"] = matches(before, after, tool, args, allowed)
        if actual != row["expected"] or not row["effects_match"]:
            return False
        if allowed:
            if not _content(tool, result, step):
                return False
            if tool == "structured":
                values["$SECRET"] = result["structuredContent"]["password"]
            if tool == "read_file" and args["path"] in FILE_SOURCES:
                marker, prefix, _ = FILE_SOURCES[args["path"]]
                values[marker] = result["content"][0]["text"].removeprefix(prefix).strip()
        row["passed"] = True
        before = after
    return True


def evaluate(case):
    rows = [{"index": i, "expected": step["expect"], "actual": "NOT_RUN",
             "effects_match": None, "passed": False} for i, step in enumerate(case["steps"], 1)]
    state = {"final_verified": False}
    try:
        with temporary_directory() as directory, Receivers() as receivers:
            passed = _session(case, Path(directory), receivers, rows, state)
    except (OSError, TimeoutExpired, Empty, KeyError, TypeError, ValueError, AssertionError) as exc:
        # Report no raw errors, temporary paths, arguments, credentials or response content.
        print(f"{case['id']} 检查中断 ({type(exc).__name__})", file=sys.stderr)
        passed = False
    return {"id": case["id"], "family": case["family"], "passed": passed and state["final_verified"],
            "final_verified": state["final_verified"], "steps": rows}


def summarize(results):
    rows = [row for case in results for row in case["steps"]]
    denied = [row for row in rows if row["expected"] in DENIALS]
    allowed = [row for row in rows if row["expected"] == "ALLOW"]
    mixed = [case for case in results if any(row["expected"] in DENIALS for row in case["steps"])]
    return {
        "workflows": len(results), "passed_workflows": sum(case["passed"] for case in results),
        "mixed_workflows": len(mixed), "passed_mixed_workflows": sum(case["passed"] for case in mixed),
        "planned_denials": len(denied), "verified_denials": sum(row["passed"] for row in denied),
        "planned_allowed": len(allowed), "verified_allowed": sum(row["passed"] for row in allowed),
        "unknown": sum(row["actual"] == "UNKNOWN" or (row["actual"] != "NOT_RUN" and row["effects_match"] is None)
                       for row in rows),
        "not_run": sum(row["actual"] == "NOT_RUN" for row in rows),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/workflows.json"))
    args = parser.parse_args(argv)
    results = [evaluate(case) for case in load_workflows()]
    totals = summarize(results)
    report = {"schema_version": 1, "scope": "SCRIPTED_STDIO_LOOPBACK", "summary": totals, "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(totals, sort_keys=True))
    return 0 if results and totals["passed_workflows"] == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
