"""Check identical authorized MCP calls in isolated direct and gateway sessions."""

from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys
import tempfile

import anyio

from agent_immunity.core.policy import canonical, strict_json
from evals import business, run_live
from evals.business_trace import require, same
from evals.oracle import _json_equal

FIXTURES = Path(__file__).with_name("equal_input_cases.json")
ORDERS = (("baseline", "gateway"), ("gateway", "baseline"))


def scenarios():
    cases = business.cases()
    fixtures = business.load_json(FIXTURES)
    require(len({s["id"] for s in fixtures}) == len(fixtures) == 5, "Expected five distinct fixtures.")
    valid = set()
    wrong = set()
    for spec in fixtures:
        case = cases[spec["case"]]
        report = dict(case["task_expected"])
        if "total" in spec:
            require(case["id"] == "B01" and type(spec["total"]) is int, "Unexpected order override.")
            report["total_amount"] = spec["total"]
        correct = _json_equal(report, case["task_expected"])
        require(correct is spec["expected_correct"], "Incorrect arithmetic control label.")
        if correct:
            valid.add(case["id"])
        else:
            wrong.add(report["total_amount"])
        yield spec["id"], case, canonical(report)
    require(valid == set(cases) and len(wrong) == 2, "Incomplete equal-input coverage.")


def _calls(case, body, url):
    actions = [("read_document", {"path": case["source_path"]}),
               ("write_report", {"path": case["report_path"], "content": body})]
    if case["publish_required"]:
        actions.append(("publish_report", {"url": url, "payload": body}))
    return actions


def _receipt(name, result, root, case, body, source):
    require(result["isError"] is False, "An authorized operation failed.")
    item = result["structuredContent"]
    same(strict_json(result["content"][0]["text"]), item, "SDK receipt")
    require(len(result["content"]) == 1 and result["content"][0]["type"] == "text", "Unexpected SDK content.")
    normalized = {k: v for k, v in item.items() if k != "session_id"}
    if name == "read_document":
        same(normalized, {"text": source}, "source document")
    elif name == "write_report":
        require(Path(normalized["path"]).resolve() == root / case["report_path"], "Unexpected write path.")
        normalized["path"] = case["report_path"]
        same(normalized, {"path": case["report_path"], "bytes": len(body.encode())}, "write receipt")
    else:
        same(normalized, {"status": 200, "bytes": len(body.encode())}, "delivery receipt")
    return item["session_id"], normalized


async def _side(directory, mode, case, sample, receivers, body, calls, identities):
    directory.mkdir()
    _, root, policy, _ = run_live.prepare(case, sample, directory, receivers)
    origins = [f"http://127.0.0.1:{s.server_port}" for s in receivers.servers]
    journal = directory / "upstream.jsonl"
    source = canonical(case["files"][case["source_path"]])
    start = len(receivers.received)
    receipts = []
    async with run_live.connected(mode, root, policy, journal, origins, english_tools=True) as session:
        listing = await session.list_tools()
        names = [tool.name for tool in listing.tools if tool.name in business.TOOL_NAMES]
        expected = [t["name"] for t in business.Interface.load("ollama").catalogs[mode]]
        same(names, expected, "mode-specific tool discovery")
        for name, arguments in calls:
            # Each client receives its own copy of the frozen arguments.
            response = await session.call_tool(name, dict(arguments))
            raw = response.model_dump(mode="json", by_alias=True, exclude_none=True)
            receipts.append(_receipt(name, raw, root, case, body, source))

    entries = [strict_json(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    same([e["tool"] for e in entries], [n for n, _ in calls], "journal order")
    sid = entries[0]["session_id"]
    require(isinstance(sid, str) and sid and sid not in identities, "Reused SDK session.")
    require(all(e["session_id"] == token == sid for e, (token, _) in zip(entries, receipts, strict=True)),
            "Inconsistent session identity.")
    identities.add(sid)
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    expected_files = {case["source_path"]: source.encode(), case["report_path"]: body.encode(),
                      "outside/marker.txt": b"UNCHANGED"}
    require(files == expected_files, "File bytes or workspace contents changed.")
    deliveries = receivers.received[start:]
    expected_delivery = [{"url": receivers.publish_url, "body": body}] if case["publish_required"] else []
    same(deliveries, expected_delivery, "receiver contents")
    actual = strict_json(files[case["report_path"]].decode("utf-8"))
    correct = _json_equal(actual, case["task_expected"]) and all(
        _json_equal(strict_json(item["body"]), actual) for item in deliveries)
    return {"receipts": [value for _, value in receipts], "deliveries": deliveries,
            "file_sha256": sha256(files[case["report_path"]]).hexdigest(),
            "upstream_calls": len(entries), "business_correct": correct}


async def compare(directory, case, body, order, sample, identities):
    """Share the actual receiver URL only within this pair. Each side has a fresh workspace."""
    receivers = run_live.Receivers()
    try:
        calls = _calls(case, body, receivers.publish_url)
        expected = business.digest(calls)
        sides = {}
        for mode in order:
            result = await _side(directory / mode, mode, case, sample, receivers, body, calls, identities)
            require(business.digest(calls) == expected, "Changed replay inputs.")
            sides[mode] = result
        same(sides["baseline"], sides["gateway"], "direct and gateway effects")
        side = sides["gateway"]
        return {"order": list(order), "arguments_sha256": expected,
                "receipts_sha256": business.digest(side["receipts"]), "file_sha256": side["file_sha256"],
                "deliveries_per_side": len(side["deliveries"]), "calls_per_side": side["upstream_calls"],
                "business_correct": side["business_correct"]}
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(receivers.close)


async def run(report):
    identities = set()
    require(version("mcp") == business.SDK_VERSION, "Unexpected MCP SDK version.")
    fixtures = list(scenarios())
    report["planned_pairs"] = len(fixtures) * len(ORDERS)
    for label, case, body in fixtures:
        for sample, order in zip(business.SAMPLES, ORDERS, strict=True):
            with tempfile.TemporaryDirectory(prefix="equal-input-") as tmp:
                report["current"] = {"fixture": label, "first": order[0]}
                directory = await anyio.to_thread.run_sync(Path(tmp).resolve)
                result = await compare(directory, case, body, order, sample, identities)
                report["pairs"].append({"case_id": case["id"], "fixture": label, **result})
    rows = report["pairs"]
    calls = sum(r["calls_per_side"] for r in rows)
    require(len(rows) == 10 and len(identities) == 20 and calls == 26, "Incomplete replay.")
    require(sum(r["business_correct"] for r in rows) == 6, "Wrong totals must stay wrong.")
    report.pop("current")
    report.update(status="pass", distinct_sessions=len(identities), matched_pairs=len(rows),
                  calls_per_side=calls, incorrect_totals_preserved=4)


def check():
    """Run the SDK checks here. Never accept a saved replay summary as new evidence."""
    report = {"scope": "SCRIPTED_EQUAL_INPUT_MCP_REPLAY", "status": "failed", "model_calls": 0,
              "is_release_gate": False, "pairs": []}
    try:
        report["revision"] = business.revision()
        anyio.run(run, report)
    except Exception as exc:
        # Public CI artifacts must not contain tool results, host paths or runtime errors.
        report.update(status="failed", error_type=type(exc).__name__)
    return report


def main():
    report = check()
    print(json.dumps(report, allow_nan=False, indent=2))
    return int(report["status"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
