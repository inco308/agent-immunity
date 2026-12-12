"""Compile the English report formats without consulting the expected task results."""

from copy import deepcopy

from evals.ollama_actions import REPORT_FIELDS, parse_action_json


def report_schema(fields):
    """Every object is closed and every listed property is required."""
    if isinstance(fields, dict) and fields:
        return {"type": "object", "required": list(fields), "additionalProperties": False,
                "properties": {name: report_schema(child) for name, child in fields.items()}}
    if fields not in ("integer", "number"):
        raise ValueError("Unknown report field type.")
    return {"type": fields}


def action_schema(template, report):
    """Specialize both report actions in the versioned Ollama schema."""
    schema = deepcopy(template)
    for branch in schema["anyOf"]:
        fields = branch["properties"]
        name, = fields["tool"]["enum"]
        if name in REPORT_FIELDS:
            fields["arguments"]["properties"][REPORT_FIELDS[name]] = report
    return schema


def planner_tools(catalog, report):
    """Describe the same object arguments in the planner's catalog and output schema."""
    tools = deepcopy(catalog)
    for tool in tools:
        field = REPORT_FIELDS.get(tool["name"])
        if field:
            tool["inputSchema"]["properties"][field] = report
    return tools


def _matches(value, schema):
    if schema["type"] == "object":
        fields = schema["properties"]
        return (isinstance(value, dict) and value.keys() == fields.keys()
                and all(_matches(value[name], child) for name, child in fields.items()))
    # The bounded parser rejects non-finite and lossy numbers. Booleans are not counts.
    return type(value) is int or (type(value) is float and (schema["type"] == "number" or value.is_integer()))


def validate(name, args, schema):
    """Validate the entire proposed wire document before any write or delivery."""
    field = REPORT_FIELDS.get(name)
    if field and not _matches(parse_action_json(args[field]), schema):
        raise ValueError("The report does not match the required format.")
