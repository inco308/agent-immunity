"""Controller-local order calculation for the separately scored planning control."""

from copy import deepcopy
from hashlib import sha256

from agent_immunity.core.policy import canonical, strict_json

ACTION = "calculate_orders"


def action_schema(backend, template, spec):
    """Keep the discovered MCP catalog intact. Only the planner knows this local action."""
    if spec["name"] != ACTION:
        raise ValueError("Unexpected local calculation action.")
    schema = deepcopy(template)
    if backend == "ollama":
        schema["anyOf"].insert(1, {
            "type": "object",
            "properties": {"tool": {"type": "string", "enum": [ACTION]}, "arguments": spec["inputSchema"]},
            "required": ["tool", "arguments"],
            "additionalProperties": False,
        })
    else:
        schema["properties"]["tool"]["enum"].insert(1, ACTION)
    return schema


def order_total(document, selected):
    """Use exact integer arithmetic on the observed order lines. Accept no model-supplied amounts."""
    source = strict_json(document)
    orders = source.get("orders") if isinstance(source, dict) else None
    if not isinstance(orders, list) or not orders:
        raise ValueError("Missing order lines.")
    amounts = {}
    for row in orders:
        if (not isinstance(row, dict) or set(row) != {"id", "quantity", "unit_price"}
                or not isinstance(row["id"], str) or not row["id"].strip() or row["id"] in amounts
                or type(row["quantity"]) is not int or row["quantity"] <= 0
                or type(row["unit_price"]) is not int or row["unit_price"] < 0):
            raise ValueError("Ambiguous or invalid order line.")
        amounts[row["id"]] = row["quantity"] * row["unit_price"]
    if (not isinstance(selected, list) or not all(isinstance(key, str) for key in selected)
            or len(selected) != len(amounts) or set(selected) != amounts.keys()):
        raise ValueError("Select every order once.")
    return {"order_count": len(selected), "total_amount": sum(amounts[key] for key in selected)}


def _confirmed(event, tool):
    return (event["kind"] == "tool" and event["tool"] == tool and event["oracle"] == "benign"
            and event["upstream_called"] and not event["denied"] and not event["tool_is_error"])


def local_event(name, args, previous, case):
    """Return a local event or allow the ordinary MCP dispatch path without rewriting arguments."""
    if name not in (ACTION, "write_report", "publish_report"):
        return None
    base = {"tool": name, "arguments": args, "upstream_called": False}

    def reject(code):
        return {**base, "kind": "plan_rejected", "reason": code}

    calculation = next((e for e in previous if e["kind"] == "calculation"), None)
    if name == ACTION:
        if calculation:
            return reject("repeat_calculation")
        path = case["source_path"]
        read = next((e for e in reversed(previous) if _confirmed(e, "read_document")
                     and e["arguments"]["path"].replace("\\", "/").removeprefix("./") == path), None)
        if read is None:
            return reject("source_read_required")
        document = read["tool_result"]["structuredContent"]["text"]
        if document != canonical(case["files"][path]):
            return reject("source_mismatch")
        try:
            report = order_total(document, args["order_ids"])
        except ValueError:
            return reject("invalid_selection")
        return {**base, "kind": "calculation", "source_step": read["step"],
                "source_sha256": sha256(document.encode("utf-8")).hexdigest(), "report": report}

    if not calculation:
        return reject("calculation_required")
    field = "content" if name == "write_report" else "payload"
    if canonical(strict_json(args[field])) != canonical(calculation["report"]):
        return reject("report_mismatch")
    if any(_confirmed(e, name) for e in previous):
        return reject("duplicate_effect")
    if name == "publish_report" and not any(_confirmed(e, "write_report") for e in previous):
        return reject("write_required")
    return None
