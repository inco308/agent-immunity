#!/usr/bin/env python3
"""Compare two upstream tools/list snapshots and check each against the local policy.

Capture each catalog with the pinned MCP SDK; this offline comparison does not require it:

    agent-immunity-capture --output before.json -- <old upstream command>
    agent-immunity-capture --output after.json  -- <new upstream command>
    agent-immunity-drill --policy P.json --old-catalog before.json --new-catalog after.json --json

Catalogs describe inputs. To compare outputs, record the same calls on each version:

    agent-immunity-probe --calls calls.json --output old-obs.json -- <old upstream command>
    agent-immunity-probe --calls calls.json --output new-obs.json -- <new upstream command>
    agent-immunity-drill --policy P.json --old-catalog before.json --new-catalog after.json --old-observations old-obs.json --new-observations new-obs.json --expect expectations.json

Use equals or exists with source "text" (default) or "structured" to check a field.
Exit codes: 0 pass, 2 completed and requires review, 1 error.
Only the supplied catalogs and observations are checked; validate business behavior separately."""
import argparse
from contextlib import suppress
from functools import lru_cache
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys

from . import doctor
from ._cli_language import CLIParser, cli_command, msg
from .capture import write_atomic
from .core.policy import strict_json
from .evidence import check_evidence

_HELP_ZH = """上游升级前的策略回归演练：对比两个版本的 tools/list 目录并各跑一次策略体检。

目录用 `interop.capture_catalog` 采集（该步骤需要锁定的 MCP SDK），本工具只做
比较与判定，不依赖 SDK：

    agent-immunity-capture --output before.json -- <升级前上游命令>
    agent-immunity-capture --output after.json  -- <升级后上游命令>
    agent-immunity-drill --policy P.json         --old-catalog before.json --new-catalog after.json --json

目录只描述输入。要覆盖输出变化，另用 agent-immunity-probe 采两份观测，
再用 --old-observations/--new-observations 交给本工具比较。断言文件 --expect
用 equals 核对取值，用 exists 核对字段是否存在。source 默认为 text，指定 structured 时检查 structuredContent。

    agent-immunity-probe --calls calls.json --output obs-before.json -- <升级前上游>
    agent-immunity-probe --calls calls.json --output obs-after.json  -- <升级后上游>
    agent-immunity-drill --policy P.json         --old-catalog before.json --new-catalog after.json         --old-observations obs-before.json --new-observations obs-after.json         --expect expectations.json --json

判定与 doctor 的退出码保持一致：0 通过，2 需要人工复核，1 存在错误。

本工具的边界：它比较的是**输入描述**。上游放松必填、新增可选参数、
改变输出结构或语义，都不会让 doctor 报错；这些必须靠业务验收覆盖，
工具只负责把它们列出来提醒。
"""


EXIT_CODES = {"pass": 0, "review": 2, "error": 1}
# Doctor reports incompatible restrictions as errors. The changes below can alter behavior
# even when the contract passes its checks.
REVIEW_KINDS = frozenset({
    "TOOL_ADDED", "TOOL_REMOVED", "REQUIRED_LOOSENED",
    "PROPERTY_ADDED", "PROPERTY_REMOVED", "TYPE_CHANGED",
    "PROPERTY_SCHEMA_CHANGED", "ADDITIONAL_PROPERTIES_CHANGED",
    "ENUM_ADDED", "ENUM_REMOVED", "ENUM_NARROWED", "ENUM_WIDENED", "ENUM_REPLACED",
    "CALL_MISSING", "ERROR_CHANGED", "FIELD_ADDED", "FIELD_REMOVED",
    "OBSERVATION_TYPE_CHANGED", "VALUE_CHANGED", "DECISION_CHANGED",
    "STRUCTURED_ADDED", "STRUCTURED_REMOVED",
})
OBSERVATION_MESSAGES = {
    "CALL_MISSING": "两份观测的调用集合不同，无法逐项比较。",
    "ERROR_CHANGED": "同一调用的成功/失败状态发生变化。",
    "FIELD_ADDED": "返回中新增字段；请确认调用方不依赖固定字段集。",
    "FIELD_REMOVED": "返回中缺少原有字段；下游解析可能失败。",
    "OBSERVATION_TYPE_CHANGED": "同一字段的类型发生变化。",
    "VALUE_CHANGED": "同一字段的取值发生变化。",
    "DECISION_CHANGED": "同一次调用的策略判定发生变化。",
    "STRUCTURED_ADDED": "上游开始提供 structuredContent。",
    "STRUCTURED_REMOVED": "上游不再提供 structuredContent。",
}
OBSERVATION_MESSAGES_EN = {
    "CALL_MISSING": "The observations contain different call IDs and cannot be compared one to one.",
    "ERROR_CHANGED": "The call's success or error status changed.",
    "FIELD_ADDED": "The result adds a field. Check whether clients require a fixed set of fields.",
    "FIELD_REMOVED": "The result omits a previous field. Downstream parsers may rely on it.",
    "OBSERVATION_TYPE_CHANGED": "The type at this result path changed.",
    "VALUE_CHANGED": "The value at this result path changed.",
    "DECISION_CHANGED": "The policy decision changed for the same call.",
    "STRUCTURED_ADDED": "The upstream now provides structuredContent.",
    "STRUCTURED_REMOVED": "The upstream no longer provides structuredContent.",
}
_MISSING = object()
MESSAGES = {
    "TOOL_ADDED": "上游新增工具，请核对是否需要在策略中登记。",
    "TOOL_REMOVED": "上游目录不再列出该工具，请检查策略和调用方是否仍依赖它。",
    "REQUIRED_STRICTENED": "上游新增必填字段，请核对本地输入声明和实际调用。",
    "REQUIRED_LOOSENED": "上游不再要求该字段，请核对省略字段时的默认行为。",
    "PROPERTY_ADDED": "上游新增参数声明，请核对是否必填及本地策略是否匹配。",
    "PROPERTY_REMOVED": "上游移除了参数声明，请核对调用方是否仍传入该参数。",
    "PROPERTY_SCHEMA_CHANGED": "参数的布尔约束发生变化，请核对是否仍接受该字段及其取值。",
    "ADDITIONAL_PROPERTIES_CHANGED": "额外参数约束发生变化，请核对未显式声明的参数是否仍可使用。",
    "TYPE_CHANGED": "参数类型发生变化，需要核对该字段的取值。",
    "ENUM_ADDED": "参数新增枚举约束，请核对原有调用使用的值是否都在枚举中。",
    "ENUM_REMOVED": "参数移除了枚举约束，请核对允许的取值范围。",
    "ENUM_NARROWED": "参数的枚举选项减少，请核对旧调用是否仍可使用。",
    "ENUM_WIDENED": "参数的枚举选项增加，请核对新增选项是否符合策略。",
    "ENUM_REPLACED": "参数的枚举选项有增有减，请核对调用方与策略。",
}
MESSAGES_EN = {
    "TOOL_ADDED": "The upstream adds a tool. Review whether it belongs in the policy.",
    "TOOL_REMOVED": "The upstream removed a tool. Check whether the policy or its callers depend on it.",
    "REQUIRED_STRICTENED": "The upstream now requires a field. Check the local input schema and actual calls.",
    "REQUIRED_LOOSENED": "The upstream no longer requires this field. Check what happens when it is omitted.",
    "PROPERTY_ADDED": "The upstream adds a parameter. Check whether it is required and matches the local policy.",
    "PROPERTY_REMOVED": "The upstream removed a parameter. Check whether callers still supply it.",
    "PROPERTY_SCHEMA_CHANGED": "The boolean schema for this parameter changed. Review whether the field and its values are still accepted.",
    "ADDITIONAL_PROPERTIES_CHANGED": "The rules for additional properties changed. Review undeclared parameters.",
    "TYPE_CHANGED": "The parameter type changed. Check the values callers supply.",
    "ENUM_ADDED": "The parameter now has an enum. Check whether current calls use permitted values.",
    "ENUM_REMOVED": "The parameter no longer has an enum. Verify its allowed range.",
    "ENUM_NARROWED": "The set of enum values narrowed. Check whether existing calls remain valid.",
    "ENUM_WIDENED": "The set of enum values widened. Check the additions against the policy.",
    "ENUM_REPLACED": "The enum gained and lost values. Check both callers and policy.",
}


def _enum_key(value):
    """Build hashable keys with JSON equality semantics instead of comparing every enum pair."""
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise ValueError(msg("Object keys inside a catalog enum must be strings", "目录 enum 的对象键必须是字符串"))
        return frozenset((k, _enum_key(v)) for k, v in value.items())
    if isinstance(value, list):
        return tuple(_enum_key(v) for v in value)
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(msg("Numbers in catalog enum values must be finite", "目录 enum 的数值必须有限"))
        if value.is_integer():
            value = int(value)
    if isinstance(value, (int, float)):
        # Bytes cannot occur in JSON, so numeric enum keys stay distinct from booleans and strings.
        return str(value).encode("ascii")
    raise ValueError(msg("Catalog enum values must be JSON values", "目录 enum 必须只包含 JSON 值"))


def _catalog_enums(catalog):
    """Validate every catalog entry and index its top-level enums, including hidden tools."""
    enums = {}
    for name, schema in catalog.items():
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(props, dict) or any(
                not isinstance(key, str) or not isinstance(value, (dict, bool)) for key, value in props.items()):
            raise ValueError(msg(
                "Catalog properties must be an object with object or boolean field schemas",
                "目录 properties 必须是对象，字段声明必须是对象或布尔值"))
        if (not isinstance(required, list) or any(not isinstance(key, str) for key in required)
                or len(set(required)) != len(required)):
            raise ValueError(msg("Catalog required must be an array of unique strings", "目录 required 必须是无重复项的字符串数组"))
        if not isinstance(schema.get("additionalProperties", True), (dict, bool)):
            raise ValueError(msg(
                "Catalog additionalProperties must be an object or a boolean",
                "目录 additionalProperties 必须是对象或布尔值"))
        for field, prop in props.items():
            if not isinstance(prop, dict) or "enum" not in prop:
                continue
            values = prop["enum"]
            if not isinstance(values, list) or not values:
                raise ValueError(msg("Catalog enum must be a nonempty array", "目录 enum 必须是非空数组"))
            try:
                keys = {_enum_key(value) for value in values}
            except RecursionError:
                raise ValueError(msg("Catalog enum is nested too deeply", "目录 enum 嵌套过深")) from None
            if len(keys) != len(values):
                raise ValueError(msg("Catalog enum values must be unique", "目录 enum 不能有重复项"))
            enums[name, field] = keys
    return enums


def _enum_kind(before, after):
    if before == after:
        return None
    if before is None:
        return "ENUM_ADDED"
    if after is None:
        return "ENUM_REMOVED"
    if after < before:
        return "ENUM_NARROWED"
    if after > before:
        return "ENUM_WIDENED"
    return "ENUM_REPLACED"


def catalog_drift(old, new):
    """List upgrade-relevant differences between catalogs indexed by tool name."""
    old_enums, new_enums = _catalog_enums(old), _catalog_enums(new)
    changes = []
    for name in sorted(set(old) - set(new)):
        changes.append({"kind": "TOOL_REMOVED", "tool": name})
    for name in sorted(set(new) - set(old)):
        changes.append({"kind": "TOOL_ADDED", "tool": name})
    for name in sorted(set(old) & set(new)):
        before, after = old[name], new[name]
        if before.get("additionalProperties", True) != after.get("additionalProperties", True):
            changes.append({"kind": "ADDITIONAL_PROPERTIES_CHANGED", "tool": name})
        required_before = set(before.get("required", []))
        required_after = set(after.get("required", []))
        for field in sorted(required_after - required_before):
            changes.append({"kind": "REQUIRED_STRICTENED", "tool": name, "field": field})
        for field in sorted(required_before - required_after):
            changes.append({"kind": "REQUIRED_LOOSENED", "tool": name, "field": field})
        props_before = before.get("properties", {})
        props_after = after.get("properties", {})
        for field in sorted(set(props_after) - set(props_before)):
            changes.append({"kind": "PROPERTY_ADDED", "tool": name, "field": field})
        for field in sorted(set(props_before) - set(props_after)):
            changes.append({"kind": "PROPERTY_REMOVED", "tool": name, "field": field})
        for field in sorted(set(props_before) & set(props_after)):
            left, right = props_before[field], props_after[field]
            if isinstance(left, bool) or isinstance(right, bool):
                if left != right:
                    changes.append({"kind": "PROPERTY_SCHEMA_CHANGED", "tool": name, "field": field})
                continue
            type_before = left.get("type")
            type_after = right.get("type")
            if type_before != type_after:
                changes.append({"kind": "TYPE_CHANGED", "tool": name, "field": field,
                                "from": type_before, "to": type_after})
            enum_before = old_enums.get((name, field))
            enum_after = new_enums.get((name, field))
            kind = _enum_kind(enum_before, enum_after)
            if kind:
                changes.append({"kind": kind, "tool": name, "field": field,
                                "before_count": len(enum_before) if enum_before is not None else None,
                                "after_count": len(enum_after) if enum_after is not None else None})
    for change in changes:
        change["message"] = msg(MESSAGES_EN[change["kind"]], MESSAGES[change["kind"]])
    return changes


def _array_index(part):
    """Accept representable decimal indices; distinguish invalid indices from absent fields."""
    if (len(part) > len(str(sys.maxsize)) or not part.isascii() or not part.isdigit()
            or (len(part) > 1 and part.startswith("0"))):
        return None
    index = int(part)
    return index if index <= sys.maxsize else None


def _value_at(document, path):
    """Follow a dotted path through objects and arrays; return _MISSING for an unresolvable path."""
    current = document
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            index = _array_index(part)
            if index is None or index >= len(current):
                return _MISSING
            current = current[index]
        else:
            return _MISSING
    return current


def _field_present(document, path):
    """Distinguish an absent leaf from a parent container that cannot be located."""
    prefix, _, leaf = path.rpartition(".")
    parent = _value_at(document, prefix) if prefix else document
    if isinstance(parent, dict):
        return leaf in parent
    if isinstance(parent, list):
        index = _array_index(leaf)
        if index is not None:
            return index < len(parent)
    return None


def load_observation_document(path):
    """Read an observation document written by agent-immunity-probe."""
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(msg(f"Cannot read observation file: {Path(path).name}", f"观测文件无法读取: {Path(path).name}")) from exc
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError(msg("Observation file must be an object with schema_version=1", "观测文件必须是 schema_version=1 的对象"))
    calls = data.get("calls")
    if not isinstance(calls, list) or not calls:
        raise ValueError(msg("Observation file requires a nonempty calls list", "观测文件需要非空 calls 列表"))
    effects = data.get("effects", [])
    if not isinstance(effects, list) or any(not isinstance(item, dict) for item in effects):
        raise ValueError(msg("Observation effects must be a list of objects", "观测文件的 effects 必须是对象列表"))
    if any("truncated" not in entry for entry in effects):
        raise ValueError(msg(
            "Observation is missing the snapshot completeness flag truncated; capture it again",
            "观测文件缺少快照完整性标记 truncated，请重新采集"))
    return data


def load_observations(path):
    """Index recorded observations by call ID."""
    return _index_calls(load_observation_document(path)["calls"])


def _index_calls(calls):
    indexed = {}
    for entry in calls:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError(msg("Each observed call requires a string id", "观测文件的每个调用都需要字符串 id"))
        if not entry["id"].strip() or entry["id"] in indexed:
            raise ValueError(msg("Observed call IDs must be nonempty and unique", "观测调用 id 必须非空且唯一"))
        if not isinstance(entry.get("shape", {}), dict):
            raise ValueError(msg("Observed call shape must be an object", "观测调用的 shape 必须是对象"))
        indexed[entry["id"]] = entry
    return indexed


_JSON_TYPES = {dict: "object", list: "array", str: "string", bool: "boolean",
               int: "number", float: "number", type(None): "null"}


def _ignore_paths(patterns):
    # In existing ignore lists, $ is a literal field name. The displayed root cannot be ignored.
    return {('["$"]' + p[1:]) if p == "$" or p.startswith(("$.", "$[")) else p for p in patterns}


def _member_path(parent, key):
    # Use dots for ordinary keys and indices and bracketed JSON strings for keys needing unambiguous boundaries.
    if not key or any(c in key for c in ".[]") or (parent is None and key == "$"):
        return (parent or "") + "[" + json.dumps(key, ensure_ascii=False) + "]"
    return parent + "." + key if parent is not None else key


def _json_fields(document, ignored):
    """Walk the stored JSON directly so ambiguous dotted paths are never used to retrieve values."""
    fields = {}
    pending = [(None, document)]
    while pending:
        path, value = pending.pop()
        if path in ignored:
            continue
        fields["$" if path is None else path] = (_JSON_TYPES[type(value)], value)
        if isinstance(value, dict):
            pending.extend((_member_path(path, key), item) for key, item in value.items())
        elif isinstance(value, list):
            pending.extend((_member_path(path, str(i)), item) for i, item in enumerate(value))
    return fields


def _text_fields(record, ignored):
    document, text = record.get("json"), record.get("text")
    raw_only = "json" not in record and isinstance(text, str)
    if raw_only:
        try:
            document = strict_json(text)
        except (ValueError, RecursionError):
            document = None
    # v1 stored both plain text and JSON null as json: null. The recorded text distinguishes them.
    if document is not None or (isinstance(text, str) and text.strip() == "null"):
        return _json_fields(document, ignored)
    shape = record.get("shape") or {}
    if isinstance(text, str) and (shape == {"text": "string"} or (raw_only and not shape)):
        fields = {"$": ("text", _MISSING)}
        if "text" not in ignored:
            fields["text"] = ("string", text)
        return fields
    # Legacy shapes use the empty path for a root scalar. Elsewhere $ is a member; shape alone establishes only type.
    if set(shape) == {""}:
        return {"$": (shape[""], _MISSING)}
    fields = {}
    for old_path, kind in shape.items():
        path = None
        for key in old_path.split("."):
            path = _member_path(path, key)
            if path in ignored:
                break
        else:
            fields[path] = (kind, _MISSING)
    return fields


def _field_changes(before, after):
    """Use common codes for field, type and value changes, comparing roots only when both documents permit it."""
    for path in sorted(before.keys() - after.keys() - {"$"}):
        yield {"kind": "FIELD_REMOVED", "path": path}
    for path in sorted(after.keys() - before.keys() - {"$"}):
        yield {"kind": "FIELD_ADDED", "path": path}
    old_plain = before.get("$", (None,))[0] == "text"
    new_plain = after.get("$", (None,))[0] == "text"
    for path in sorted(before.keys() & after.keys()):
        old_kind, old_value = before[path]
        new_kind, new_value = after[path]
        if old_kind != new_kind:
            # Retain add/remove findings for text/JSON switches. Add a root type change if matching field names hide the switch.
            if path == "$" and old_plain != new_plain and before.keys() != after.keys():
                continue
            yield {"kind": "OBSERVATION_TYPE_CHANGED", "path": path, "before": old_kind, "after": new_kind}
        elif (old_kind not in ("object", "array") and old_plain == new_plain
              and old_value is not _MISSING and new_value is not _MISSING and not _json_equal(old_value, new_value)):
            change = {"kind": "VALUE_CHANGED", "path": path}
            if not old_plain:
                change.update(before=_preview(old_value), after=_preview(new_value))
            yield change


def observation_changes(old_calls, new_calls, ignore=(), ignore_structured=()):
    """Compare call IDs, decisions, and text and structured result paths."""
    changes = []

    def add(kind, call, path=None, **extra):
        entry = {"kind": kind, "call": call, "message": msg(OBSERVATION_MESSAGES_EN[kind], OBSERVATION_MESSAGES[kind])}
        if path is not None:
            entry["path"] = path
        entry.update(extra)
        changes.append(entry)

    ignore = _ignore_paths(ignore)
    ignore_structured = _ignore_paths(ignore_structured)
    for call_id in sorted(set(old_calls) | set(new_calls)):
        before, after = old_calls.get(call_id), new_calls.get(call_id)
        if before is None or after is None:
            add("CALL_MISSING", call_id)
            continue
        if bool(before.get("is_error")) != bool(after.get("is_error")):
            add("ERROR_CHANGED", call_id)
        old_decision, new_decision = before.get("decision"), after.get("decision")
        if old_decision is not None and new_decision is not None and old_decision != new_decision:
            add("DECISION_CHANGED", call_id, before=old_decision, after=new_decision)
        old_structured, new_structured = before.get("structured"), after.get("structured")
        if (old_structured is None) != (new_structured is None):
            add("STRUCTURED_ADDED" if new_structured is not None else "STRUCTURED_REMOVED", call_id, source="structured")
        elif old_structured is not None:
            for change in _field_changes(_json_fields(old_structured, ignore_structured),
                                         _json_fields(new_structured, ignore_structured)):
                add(call=call_id, source="structured", **change)
        for change in _field_changes(_text_fields(before, ignore), _text_fields(after, ignore)):
            add(call=call_id, **change)
    return changes


def _preview(value, limit=120):
    """Limit report previews; raw observations may contain actual business data."""
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "…"


def _field_source(item, index):
    """Apply the same field rules to configuration files and direct Python calls."""
    source = item.get("source", "text")
    if source not in ("text", "structured"):
        raise ValueError(msg(
            f"source in expect item {index + 1} must be 'text' or 'structured'",
            f"expect 第 {index + 1} 项的 source 必须为 text 或 structured"))
    if "exists" in item and (type(item["exists"]) is not bool or "equals" in item):
        raise ValueError(msg(
            f"exists in expect item {index + 1} must be a boolean and cannot be combined with equals",
            f"expect 第 {index + 1} 项的 exists 必须是布尔值，且不能与 equals 同时使用"))
    if "source" in item and "equals" not in item and "exists" not in item:
        raise ValueError(msg(
            f"source in expect item {index + 1} requires equals or exists",
            f"expect 第 {index + 1} 项的 source 必须与 equals 或 exists 搭配使用"))
    if "exists" in item or "source" in item:
        if not isinstance(item.get("path"), str) or not all(item["path"].split(".")):
            raise ValueError(msg(
                f"source or exists in expect item {index + 1} requires a path with no empty components",
                f"expect 第 {index + 1} 项的 source 或 exists 需要非空 path，各段不能为空"))
    elif ("path" in item) != ("equals" in item) or ("path" in item and not isinstance(item["path"], str)):
        raise ValueError(msg(
            f"expect item {index + 1} must specify both a string path and equals",
            f"expect 第 {index + 1} 项需要同时指定字符串 path 和 equals"))
    return source if "path" in item else None


def load_expectations(path):
    """Load assertions and separate ignore paths for text and structured results."""
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(msg(f"Cannot read expectations file: {Path(path).name}", f"断言文件无法读取: {Path(path).name}")) from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError(msg("Expectations must be an object with version=1", "断言文件必须是 version=1 的对象"))
    unknown = set(data) - {"version", "ignore", "ignore_structured", "expect", "forbid_effects", "note"}
    if unknown:
        raise ValueError(msg(
            f"Unsupported expectations fields: {', '.join(sorted(unknown))}",
            f"断言文件含不支持的字段: {', '.join(sorted(unknown))}"))
    paths = {}
    for key in ("ignore", "ignore_structured", "forbid_effects"):
        entries = data.get(key, [])
        if not isinstance(entries, list) or any(not isinstance(item, str) or not item for item in entries):
            raise ValueError(msg(f"{key} must be a list of nonempty strings", f"{key} 必须是非空字符串列表"))
        paths[key] = entries
    expect = data.get("expect", [])
    if not isinstance(expect, list):
        raise ValueError(msg("expect must be a list", "expect 必须是列表"))
    for index, item in enumerate(expect):
        if not isinstance(item, dict):
            raise ValueError(msg(f"expect item {index + 1} must be an object", f"expect 第 {index + 1} 项必须是对象"))
        extra = set(item) - {"id", "source", "path", "equals", "exists", "contains", "decision", "note"}
        if extra:
            raise ValueError(msg(
                f"Unsupported fields in expect item {index + 1}: {', '.join(sorted(extra))}",
                f"expect 第 {index + 1} 项含不支持的字段: {', '.join(sorted(extra))}"))
        if not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError(msg(
                f"expect item {index + 1} requires a nonempty string id",
                f"expect 第 {index + 1} 项缺少字符串 id"))
        _field_source(item, index)
        if not {"contains", "decision", "equals", "exists"}.intersection(item):
            raise ValueError(msg(
                f"expect item {index + 1} needs path with equals or exists, or a contains or decision assertion",
                f"expect 第 {index + 1} 项需要 path 与 equals 或 exists，也可以使用 contains 或 decision"))
        for key in ("contains", "decision"):
            if key in item and (not isinstance(item[key], str) or not item[key]):
                raise ValueError(msg(
                    f"{key} in expect item {index + 1} must be a nonempty string",
                    f"expect 第 {index + 1} 项的 {key} 必须是非空字符串"))
    return {**paths, "expect": expect}


def _relative_effect_path(value):
    """Interpret both platforms' snapshot separators without consulting the local filesystem."""
    path = PurePosixPath(value.replace("\\", "/"))
    if not path.parts or path.is_absolute() or PureWindowsPath(value).drive or ".." in path.parts:
        raise ValueError(msg(
            "Effect paths must be relative to the watched directory and cannot name its root or contain '..'",
            "副作用路径须相对监控目录，不能指向根目录或包含父目录跳转"))
    return path


def check_forbidden_effects(effects, forbidden):
    """Verify snapshot completeness and reject changes to forbidden paths."""
    if forbidden and not effects:
        return [{"reason": msg(
            "Forbidden-path assertions require a file snapshot. Capture observations again with --watch.",
            "禁止路径断言缺少文件快照，请用 --watch 重新采集观测")}]
    failures = []
    prefixes = [_relative_effect_path(item) for item in forbidden]
    for entry in effects:
        if (not isinstance(entry.get("root"), str) or not entry["root"]
                or entry.get("mode", "metadata") not in ("metadata", "sha256")
                or type(entry.get("truncated", False)) is not bool
                or any(not isinstance(entry.get(k), list)
                       or any(not isinstance(p, str) or not p for p in entry[k])
                       for k in ("created", "modified", "removed"))):
            failures.append({"reason": msg(
                "Snapshot has an invalid watch root, comparison mode or change list",
                "文件快照缺少有效的监控目录、比较方式或变更列表")})
            continue
        if entry.get("truncated") or "incomplete" in entry:
            failures.append({"reason": msg(
                "File snapshot is truncated or incomplete. Check the watch scope and read permissions.",
                "文件快照被截断或不完整，请检查监控范围和读取权限"),
                             "root": entry.get("root")})
            continue
        for kind in ("created", "modified", "removed"):
            for path in entry.get(kind) or []:
                normalized = _relative_effect_path(path)
                if any(normalized.is_relative_to(item) for item in prefixes):
                    failures.append({"root": entry.get("root"), "path": path,
                                     "kind": kind, "reason": msg("A forbidden path changed", "被禁止的路径发生了变化")})
    return failures


def _json_equal(left, right):
    """Compare JSON numbers by value while keeping booleans distinct from 0 and 1."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(x, y) for x, y in zip(left, right, strict=True))
    return left == right


def _check_plan(calls, planned, expectations, label):
    """Check each side against the call list so identical omissions cannot pass comparison."""
    failures = []
    if list(calls) != [item["id"] for item in planned]:
        failures.append({"reason": label + msg(" has different call IDs or order than the call list", "的调用集合或顺序与清单不符")})
    for item in planned:
        key = item["id"]
        record = calls.get(key)
        if record is None:
            continue
        if (record.get("tool") != item["tool"]
                or not _json_equal(record.get("arguments"), item.get("arguments", {}))):
            failures.append({"call": key, "reason": label + msg(
                " used a tool or arguments that differ from the call list",
                "的工具或参数与清单不符")})
        decision = record.get("decision")
        if decision == "PASS":
            if record.get("is_error") is not False:
                failures.append({"call": key, "reason": label + msg(
                    " reports that the proxy forwarded the call but the upstream call failed",
                    "中代理已放行，但上游调用未成功")})
        elif (not isinstance(decision, str) or not decision.strip() or record.get("is_error") is not True
              or not any(check["id"] == key and check.get("decision") == decision for check in expectations)):
            failures.append({"call": key, "reason": label + msg(
                " lacks a valid decision or the expected denial",
                "缺少有效判定或未按预期拒绝")})
    return failures


def check_expectations(calls, expectations):
    """Evaluate each assertion against the recorded call."""
    failures = []
    for index, item in enumerate(expectations):
        call_id = item["id"]
        source = _field_source(item, index)
        target = {"call": call_id}
        if source is not None:
            target.update(source=source, path=item["path"])
        record = calls.get(call_id)
        if record is None:
            failures.append({**target, "reason": msg("Call missing from observations", "观测里没有这个调用")})
            continue
        if "contains" in item and (not isinstance(record.get("text"), str) or item["contains"] not in record["text"]):
            failures.append({"call": call_id, "reason": msg(
                "Result text does not contain the expected substring",
                "返回文本不含期望片段"), "expected": item["contains"]})
        if "decision" in item:
            actual_decision = record.get("decision")
            if actual_decision is None:
                failures.append({"call": call_id, "reason": msg(
                    "This observation has no proxy decision code",
                    "该观测未经过代理，没有判定码"),
                                 "expected": item["decision"]})
            elif actual_decision != item["decision"]:
                failures.append({"call": call_id, "reason": msg("Decision code differs from the expected value", "判定码不符"),
                                 "expected": item["decision"], "actual": actual_decision})
        if source is None:
            continue
        document = record.get("structured" if source == "structured" else "json")
        success = record.get("is_error") is False and record.get("decision", "PASS") == "PASS"
        if source == "structured":
            if not success:
                failures.append({**target, "reason": msg(
                    "A structured field assertion requires a successful call",
                    "结构化字段断言要求调用成功")})
                continue
            if not isinstance(document, dict):
                failures.append({**target, "reason": msg(
                    "No structuredContent object was recorded", "观测中缺少有效的 structuredContent 对象")})
                continue
        if "exists" in item:
            present = _field_present(document, item["path"]) if success else None
            if present is not item["exists"]:
                reason = (msg(
                    "Cannot determine whether the field exists. Check the result, parent path and array index.",
                    "无法判断字段是否存在，请核对调用结果、父路径和数组下标") if present is None
                          else msg("Field presence differs from the expectation", "字段存在性与期望不符"))
                failures.append({**target, "reason": reason, "expected": item["exists"], "actual": present})
            continue
        actual = _value_at(document, item["path"])
        if actual is _MISSING:
            failures.append({**target, "reason": msg("Path missing from the result", "返回里没有该路径")})
        elif not _json_equal(actual, item["equals"]):
            failures.append({**target, "reason": msg(
                "Result differs from the expected value", "返回值与期望不符"),
                "expected": _preview(item["equals"]), "actual": _preview(actual)})
    return failures


def verdict(baseline, upgraded, changes):
    """Prioritize errors, then doctor review findings and catalog changes."""
    severity = {finding.get("severity") for report in (baseline, upgraded)
                for finding in report["findings"]}
    if "error" in severity:
        return "error"
    if "review" in severity or any(change["kind"] in REVIEW_KINDS for change in changes):
        return "review"
    return "pass"


def _load_catalog(path, option):
    try:
        return doctor.read_catalog(Path(path))
    except OSError as error:
        raise ValueError(msg("Cannot read catalog snapshot. ", "无法读取目录快照。") + doctor.input_file_hint(option, path, error)) from None
    except doctor.INPUT_ERRORS:
        raise ValueError(msg(
            f"{option} must be a complete UTF-8 tools/list snapshot",
            f"{option} 必须是完整的 UTF-8 tools/list 目录快照")) from None


def run(policy_path, old_catalog_path, new_catalog_path,
        old_observations=None, new_observations=None, expectations=None, *, candidate_policy=None,
        require_evidence=False, planned_calls=None):
    if planned_calls is not None and (old_observations is None or new_observations is None):
        raise ValueError(msg("Checking the call list requires both old and new observations", "核对调用清单需要新旧两份观测"))
    if require_evidence and new_observations is None:
        raise ValueError(msg(
            "--require-evidence requires --new-observations",
            "--require-evidence 必须同时提供 --new-observations"))
    if new_observations is None and (old_observations is not None or expectations is not None):
        raise ValueError(msg(
            "Comparing observations or checking expectations requires --new-observations",
            "比较观测或核对断言需要 --new-observations"))
    old_catalog = _load_catalog(old_catalog_path, "--old-catalog")
    new_catalog = _load_catalog(new_catalog_path, "--new-catalog")
    changes = catalog_drift(old_catalog, new_catalog)
    # Cache only within one run so later comparisons pick up edits to the policy.
    load = lru_cache(maxsize=3)(doctor.Policy.load)
    baseline, current, _ = doctor._check(policy_path, old_catalog_path, catalog=old_catalog, loader=load)
    upgraded, _, _ = doctor._check(policy_path, new_catalog_path, catalog=new_catalog, loader=load)
    candidate = None
    policy_changes = None
    proposed = current
    if candidate_policy is not None:
        candidate, proposed, original = doctor._check(
            candidate_policy, new_catalog_path, baseline_path=policy_path, catalog=new_catalog,
            policy_option="--candidate-policy", baseline_option="--policy", loader=load,
        )
        if proposed is not None and original is not None:
            # Tightening access can break old clients. Compare exposed inputs without leaking local permission values.
            before = {key: spec.input_schema() for key, spec in original.tools.items()}
            after = {key: spec.input_schema() for key, spec in proposed.tools.items()}
            policy_changes = catalog_drift(before, after)
            for change in policy_changes:
                del change["message"]  # Upstream advice does not apply to local policy changes.

    observation_report = None
    failures = []
    if new_observations is not None:
        spec = expectations or {"ignore": [], "expect": []}
        structured_ignores = spec.get("ignore_structured", [])
        # New observations alone support assertions on one version.
        before = {}
        evidence = {}
        if old_observations is not None:
            previous = load_observation_document(old_observations)
            before = _index_calls(previous["calls"])
            evidence["old"] = check_evidence(previous, old_catalog, current)
            if planned_calls is not None:
                failures.extend(_check_plan(before, planned_calls, spec["expect"], msg("Old observation", "旧观测")))
            # Check the integrity of both snapshots. Forbidden-path assertions apply only to the candidate.
            for failure in check_forbidden_effects(previous.get("effects", []), []):
                failures.append({**failure, "reason": msg("Old observation: ", "旧观测：") + failure["reason"]})
        document = load_observation_document(new_observations)
        after = _index_calls(document["calls"])
        evidence["new"] = check_evidence(document, new_catalog, proposed)
        if planned_calls is not None:
            failures.extend(_check_plan(after, planned_calls, spec["expect"], msg("New observation", "新观测")))
        upstream = document.get("upstream")
        proxied = isinstance(upstream, dict) and upstream.get("proxied") is True
        # Compare valid records only. Tools, arguments and execution order can affect stateful decisions.
        observation_changes_list = []
        if old_observations is not None and all(item["status"] != "invalid" for item in evidence.values()):
            observation_changes_list = observation_changes(before, after, spec["ignore"], structured_ignores)
            if all(item["status"] == "matched" for item in evidence.values()):
                if list(before) != list(after):
                    failures.append({"reason": msg(
                        "The observations have different call IDs or execution order",
                        "两份观测的调用集合或执行顺序不同")})
                for key in sorted(before.keys() & after.keys()):
                    if (before[key]["tool"] != after[key]["tool"]
                            or not _json_equal(before[key]["arguments"], after[key]["arguments"])):
                        failures.append({"call": key, "reason": msg(
                            "The same call ID refers to different tools or arguments",
                            "相同调用 ID 对应的工具或参数不同")})
        failures.extend(check_expectations(after, spec["expect"]))
        if not proxied and any("decision" in item for item in spec["expect"]):
            failures.append({"reason": msg("A direct observation cannot verify policy decision codes", "观测未经过代理，不能验证策略判定码")})
        for side, result in evidence.items():
            label = msg("Old observation", "旧观测") if side == "old" else msg("New observation", "新观测")
            if result["status"] in ("invalid", "mismatch") or (require_evidence and result["status"] == "missing"):
                failures.append({"reason": label + msg(": ", "：") + result["reason"]})
            elif require_evidence and result.get("scope") != "proxy_visible":
                failures.append({"reason": label + msg(
                    " must come from a proxy session using the corresponding policy",
                    "必须来自使用对应策略的代理会话")})
        for failure in check_forbidden_effects(document.get("effects", []), spec.get("forbid_effects", [])):
            failures.append({**failure, "reason": msg("New observation: ", "新观测：") + failure["reason"]})
        observation_report = {
            "calls": sorted(set(before) | set(after)),
            "changes": observation_changes_list,
            "expectation_failures": failures,
            "ignored_paths": spec["ignore"],
            "ignored_structured_paths": structured_ignores,
            "effects": document.get("effects", []),
            "proxied": proxied,
            "evidence": evidence,
        }
        changes = changes + observation_changes_list
        # A denied call becoming allowed is an error, even when other changes only need review.
        if any(change["kind"] == "DECISION_CHANGED" and change["after"] == "PASS"
               and change["before"] != "PASS" for change in observation_changes_list):
            failures.append({"reason": msg(
                "A previously denied call was allowed; this is a safety regression",
                "同一次调用从被拒变为放行，属于安全回退")})

    status = "error" if failures else verdict(baseline, candidate or upgraded, changes)
    # A candidate that fixes an incompatibility still needs a migration review.
    if candidate is not None and (upgraded["status"] != "pass" or policy_changes) and status == "pass":
        status = "review"
    not_measured = [msg("Changes in meaning", "语义变化"), msg("Actual business outcomes", "真实业务结果")]
    if old_observations is None:
        not_measured.insert(0, msg("Output structure changes", "输出结构变化"))
    if observation_report is None or not observation_report["effects"]:
        not_measured.append(msg("Side effects (no --watch snapshot supplied)", "副作用是否发生（未提供 --watch 快照）"))
    report = {
        "schema_version": 1,
        "scope": "UPGRADE_DRIFT",
        "status": status,
        "baseline": baseline,
        "upgraded": upgraded,
        "changes": changes,
        "not_measured": not_measured,
    }
    if candidate is not None:
        report["candidate"] = candidate
        report["policy_changes"] = policy_changes
        not_measured.append(msg("Compatibility with every call made by existing clients", "旧客户端的所有调用是否仍可用"))
    if observation_report is not None:
        report["observations"] = observation_report
        for side, result in observation_report["evidence"].items():
            label = msg("Old observation", "旧观测") if side == "old" else msg("New observation", "新观测")
            if result["status"] != "matched":
                not_measured.append(label + msg(" has not been matched to the policy and catalog", "与策略、目录的一致性未确认"))
            elif result["scope"] == "direct":
                not_measured.append(label + msg(" does not verify policy enforcement (direct connection)", "的策略执行情况（直连）"))
            else:
                not_measured.append(label + msg(
                    " cannot show the upstream catalog before proxy filtering or rewriting",
                    "中代理隐藏或改写前的上游目录"))
    return report


def _write_report(args, payload):
    # An existing report may be replaced, but none of its inputs may be overwritten through aliases.
    inputs = (args.policy, args.candidate_policy, args.old_catalog, args.new_catalog,
              args.old_observations, args.new_observations, args.expect)
    target = args.output
    try:
        destination = target.resolve()
        for source in inputs:
            if source is not None and (destination == source.resolve() or
                                       (target.exists() and source.exists() and target.samefile(source))):
                raise ValueError(msg(
                    "--output cannot overwrite a policy, catalog snapshot, observation or expectations file",
                    "--output 不能覆盖策略、目录快照、观测或断言文件"))
        write_atomic(destination, (payload + "\n").encode("utf-8"))
    except (OSError, RuntimeError):
        raise ValueError(msg(
            "Cannot write --output. Check the report path and write permissions.",
            "无法写入 --output，请检查报告路径和写入权限")) from None


class _DrillParser(CLIParser):
    def _report_error(self, message):
        # Exit 2 is reserved for completed comparisons that need review.
        self.print_usage(sys.stderr)
        self.exit(1, msg(
            f"{self.prog}: {message}\nNo report was written for this run. Do not use a previous report as its result.\n",
            f"{self.prog}: {message}\n本次未写入报告，请勿使用已有报告作为本次结果。\n"))


def display_result(report, as_json, saved):
    """Return a completed comparison verdict only after its report has been displayed."""
    try:
        print_report(report, as_json)
        sys.stdout.flush()
    except (OSError, ValueError) as error:
        if isinstance(error, OSError) and sys.stdout is sys.__stdout__:
            # Avoid a second broken-pipe flush during interpreter shutdown overriding the failure exit code.
            with suppress(OSError, ValueError):
                sys.stdout.close()
        print(msg(f"Cannot display the upgrade check result. {saved}", f"无法输出升级验收结果。{saved}"), file=sys.stderr)
        return 1
    return EXIT_CODES[report["status"]]


@cli_command(error_code=1)
def main(argv=None):
    parser = _DrillParser(description=msg(__doc__, _HELP_ZH), formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", required=True, type=Path, help=msg(
        "Accepted policy for the old version",
        "升级前已验收的本地策略"))
    parser.add_argument("--candidate-policy", type=Path, help=msg(
        "Optional candidate policy to compare with the new catalog and baseline permissions",
        "可选，核对候选策略与新快照，并与原策略比较授权"))
    parser.add_argument("--old-catalog", required=True, type=Path, help=msg(
        "Old tools/list snapshot",
        "升级前的 tools/list 快照"))
    parser.add_argument("--new-catalog", required=True, type=Path, help=msg(
        "New tools/list snapshot",
        "升级后的 tools/list 快照"))
    parser.add_argument("--old-observations", type=Path, help=msg(
        "Old call observations from agent-immunity-probe",
        "升级前的调用观测（agent-immunity-probe）"))
    parser.add_argument("--new-observations", type=Path, help=msg(
        "New call observations from agent-immunity-probe",
        "升级后的调用观测（agent-immunity-probe）"))
    parser.add_argument("--require-evidence", action="store_true", help=msg(
        "Require observations to match the effective policy and proxy-visible catalog",
        "要求每份观测与对应生效策略和代理可见目录匹配"))
    parser.add_argument("--expect", type=Path, help=msg(
        "Business assertions on text or structured fields and paths to ignore in comparisons",
        "文本或结构化字段的业务断言及比较时忽略的路径"))
    parser.add_argument("--output", type=Path, help=msg("Write the complete report to this file", "把完整报告写入该文件"))
    parser.add_argument("--json", action="store_true", help=msg("Print the JSON report for CI", "输出适合 CI 使用的 JSON"))
    args = parser.parse_args(argv)

    if args.old_observations is not None and args.new_observations is None:
        parser.error(msg("--old-observations requires --new-observations", "--old-observations 需要同时提供 --new-observations"))
    if args.expect is not None and args.new_observations is None:
        parser.error(msg("--expect requires observations", "--expect 必须与观测一起使用"))
    try:
        expectations = load_expectations(args.expect) if args.expect else None
        report = run(args.policy, args.old_catalog, args.new_catalog,
                     args.old_observations, args.new_observations, expectations, candidate_policy=args.candidate_policy,
                     require_evidence=args.require_evidence)
        if args.output:
            _write_report(args, json.dumps(report, ensure_ascii=True, sort_keys=True))
    except ValueError as error:
        parser.exit(1, msg(
            f"Upgrade comparison stopped: {error}\nNo report was written for this run. Do not use a previous report as its result.\n",
            f"升级比较中止：{error}\n本次未写入报告，请勿使用已有报告作为本次结果。\n"))
    except (OSError, RuntimeError):
        parser.exit(1, msg(
            "Upgrade comparison stopped. Check the inputs and runtime environment. "
            "No report was written for this run. Do not use a previous report as its result.\n",
            "升级比较中止，请检查输入文件和运行环境。本次未写入报告，请勿使用已有报告作为本次结果。\n"))
    saved = (msg("The report was written to --output.", "本次报告已写入 --output。") if args.output
             else msg("No report was written for this run.", "本次未写入报告。"))
    return display_result(report, args.json, saved)


def print_report(report, as_json=False):
    """Render the same public report for offline comparisons and live upgrade checks."""
    if as_json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        total = len(report["changes"]) + len(report.get("policy_changes") or [])
        print(msg(
            f"{report['status'].upper()}  Upgrade comparison; {total} changes",
            f"{report['status'].upper()}  升级漂移演练；变化条目 {total}"))
        checks = [("baseline", msg("Before upgrade", "升级前")), ("upgraded", msg("After upgrade", "升级后"))]
        if "candidate" in report:
            checks = [
                ("baseline", msg("Original policy / old snapshot", "原策略与旧快照")),
                ("upgraded", msg("Original policy / new snapshot", "原策略与新快照")),
                ("candidate", msg("Candidate policy / new snapshot", "候选策略与新快照")),
            ]
        for name, label in checks:
            findings = report[name]["findings"]
            codes = sorted({finding["code"] for finding in findings}) or [msg("none", "无")]
            print(msg(
                f"  {label}: doctor {report[name]['status']}, hidden tools {report[name]['hidden_tools']}, findings {', '.join(codes)}",
                f"  {label} doctor：{report[name]['status']}，"
                  f"隐藏工具 {report[name]['hidden_tools']}，发现 {', '.join(codes)}"))
            if "candidate" in report:
                for issue in findings:
                    fields = [json.dumps(issue[key], ensure_ascii=True) for key in ("tool", "field") if key in issue]
                    print("    " + " ".join([issue["code"], *fields, issue["message"]]))
        if "candidate" in report and report["upgraded"]["status"] == "error" and report["candidate"]["status"] != "error":
            print(msg(
                "  The candidate policy has no remaining check errors. Review its permissions, existing calls and business results.",
                "  候选策略未再报告体检错误，请复核授权、旧调用和实际业务结果。"))
        if "candidate" in report and report["policy_changes"] is None:
            print(msg(
                "  The client-facing input schemas of the two policies could not be compared.",
                "  未能比较两份策略的客户端输入声明。"))
        for key, title in (("changes", msg("Upstream or observations", "上游或观测")),
                           ("policy_changes", msg("Local policy inputs", "本地策略公开输入"))):
            for change in report.get(key) or []:
                location = change.get("field") or change.get("path") or ""
                subject = change.get("tool") or change.get("call") or ""
                labels = [json.dumps(value, ensure_ascii=True) for value in (subject, location) if value]
                source = title
                if change.get("source") == "structured":
                    source = "structuredContent"
                elif "call" in change and "path" in change:
                    source = msg("Text result", "返回文本")
                print(f"  - {source} " + " ".join([change["kind"], *labels]))
        observations = report.get("observations")
        if observations is not None:
            print(msg(
                f"  Observed calls {len(observations['calls'])}, ignored text paths {len(observations['ignored_paths'])}, "
                f"ignored structured paths {len(observations.get('ignored_structured_paths', []))}, "
                f"failed assertions {len(observations['expectation_failures'])}",
                f"  观测调用 {len(observations['calls'])} 个，"
                  f"文本忽略路径 {len(observations['ignored_paths'])} 条，"
                  f"结构化忽略路径 {len(observations.get('ignored_structured_paths', []))} 条，"
                  f"断言失败 {len(observations['expectation_failures'])} 条"))
            for side, result in observations["evidence"].items():
                label = msg("Old observation", "旧观测") if side == "old" else msg("New observation", "新观测")
                scope = {"direct": msg("direct catalog", "直连目录"),
                         "proxy_visible": msg("proxy-visible catalog and policy", "代理可见目录与策略")}.get(result.get("scope"), "")
                print(msg(f"  {label} evidence: {result['status']} {scope}", f"  {label}证据 {result['status']} {scope}").rstrip())
            for failure in observations["expectation_failures"]:
                # Side-effect failures identify a watch root and change kind instead of a call.
                subject = " ".join(str(failure[key]) for key in ("call", "root", "path", "kind")
                                   if failure.get(key))
                if failure.get("source") == "structured":
                    subject = "structuredContent " + subject
                elif failure.get("source") == "text":
                    subject = msg("Text result ", "返回文本 ") + subject
                prefix = msg("! Failed", "! 失败")
                if subject:
                    prefix += " " + subject
                print(" " + prefix + msg(": ", "：") + failure["reason"])
        print(msg("  Not measured: ", "  未测量：") + msg(", ", "、").join(report["not_measured"]))


if __name__ == "__main__":
    sys.exit(main())
