"""Check the requested result channel, planned calls and observed file effects."""
import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from ._cli_language import msg
from .core.policy import strict_json

_MISSING = object()
_JSON_TYPES = {dict: "object", list: "array", str: "string", bool: "boolean",
               int: "number", float: "number", type(None): "null"}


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
            expected = item["equals"]
            want, got = _JSON_TYPES[type(expected)], _JSON_TYPES[type(actual)]
            reason = msg("Result differs from the expected value", "返回值与期望不符")
            if want != got:
                reason += msg(f" (expected {want}, got {got})", f"（期望 {want}，实际 {got}）")
            failures.append({**target, "reason": reason, "expected_type": want, "actual_type": got,
                             "expected": _preview(expected), "actual": _preview(actual)})
    return failures
