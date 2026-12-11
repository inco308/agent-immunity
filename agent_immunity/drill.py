#!/usr/bin/env python3
"""上游升级前的策略回归演练：对比两个版本的 tools/list 目录并各跑一次策略体检。

目录用 `interop.capture_catalog` 采集（该步骤需要锁定的 MCP SDK），本工具只做
比较与判定，不依赖 SDK：

    agent-immunity-capture --output before.json -- <升级前上游命令>
    agent-immunity-capture --output after.json  -- <升级后上游命令>
    agent-immunity-drill --policy P.json \
        --old-catalog before.json --new-catalog after.json --json

目录只描述输入。要覆盖输出变化，另用 agent-immunity-probe 采两份观测，
再用 --old-observations/--new-observations 交给本工具比较。断言文件 --expect
可用 equals 核对取值，用 exists 核对字段是否存在：

    agent-immunity-probe --calls calls.json --output obs-before.json -- <升级前上游>
    agent-immunity-probe --calls calls.json --output obs-after.json  -- <升级后上游>
    agent-immunity-drill --policy P.json \
        --old-catalog before.json --new-catalog after.json \
        --old-observations obs-before.json --new-observations obs-after.json \
        --expect expectations.json --json

判定与 doctor 的退出码保持一致：0 通过，2 需要人工复核，1 存在错误。

本工具的边界：它比较的是**输入描述**。上游放松必填、新增可选参数、
改变输出结构或语义，都不会让 doctor 报错；这些必须靠业务验收覆盖，
工具只负责把它们列出来提醒。
"""
import argparse
from contextlib import suppress
from functools import lru_cache
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys

from . import doctor
from ._cli_encoding import configure_cli_output
from .capture import write_atomic
from .core.policy import strict_json
from .evidence import check_evidence

EXIT_CODES = {"pass": 0, "review": 2, "error": 1}
# 合同变严会被 doctor 直接判错；这里列出的是 doctor 不会报错、
# 但升级后行为可能变化的变化类型。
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


def _enum_key(value):
    """按 JSON 语义构造可散列的键，避免两份枚举逐对比较。"""
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise ValueError("目录 enum 的对象键必须是字符串")
        return frozenset((k, _enum_key(v)) for k, v in value.items())
    if isinstance(value, list):
        return tuple(_enum_key(v) for v in value)
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("目录 enum 的数值必须有限")
        if value.is_integer():
            value = int(value)
    if isinstance(value, (int, float)):
        # JSON 没有 bytes 类型，能与布尔值、字符串区分，1 和 1.0 则使用同一个键。
        return str(value).encode("ascii")
    raise ValueError("目录 enum 必须只包含 JSON 值")


def _catalog_enums(catalog):
    """校验整个目录并索引顶层枚举，包括未登记和单侧出现的工具。"""
    enums = {}
    for name, schema in catalog.items():
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(props, dict) or any(
                not isinstance(key, str) or not isinstance(value, (dict, bool)) for key, value in props.items()):
            raise ValueError("目录 properties 必须是对象，字段声明必须是对象或布尔值")
        if (not isinstance(required, list) or any(not isinstance(key, str) for key in required)
                or len(set(required)) != len(required)):
            raise ValueError("目录 required 必须是无重复项的字符串数组")
        if not isinstance(schema.get("additionalProperties", True), (dict, bool)):
            raise ValueError("目录 additionalProperties 必须是对象或布尔值")
        for field, prop in props.items():
            if not isinstance(prop, dict) or "enum" not in prop:
                continue
            values = prop["enum"]
            if not isinstance(values, list) or not values:
                raise ValueError("目录 enum 必须是非空数组")
            try:
                keys = {_enum_key(value) for value in values}
            except RecursionError:
                raise ValueError("目录 enum 嵌套过深") from None
            if len(keys) != len(values):
                raise ValueError("目录 enum 不能有重复项")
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
    """列出两个目录之间与升级相关的差异；输入是 {工具名: inputSchema}。"""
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
        change["message"] = MESSAGES[change["kind"]]
    return changes


def _array_index(part):
    """只接收可表示的十进制数组下标，避免无界整数转换或把非法下标当作字段缺失。"""
    if (len(part) > len(str(sys.maxsize)) or not part.isascii() or not part.isdigit()
            or (len(part) > 1 and part.startswith("0"))):
        return None
    index = int(part)
    return index if index <= sys.maxsize else None


def _value_at(document, path):
    """按点号路径取值；数组用下标。取不到时返回 _MISSING。"""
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


def _field_present(record, path):
    """只有成功调用且父容器可定位时才能判断末端是否存在。"""
    if record.get("is_error") is not False or record.get("decision", "PASS") != "PASS":
        return None
    prefix, _, leaf = path.rpartition(".")
    document = record.get("json")
    parent = _value_at(document, prefix) if prefix else document
    if isinstance(parent, dict):
        return leaf in parent
    if isinstance(parent, list):
        index = _array_index(leaf)
        if index is not None:
            return index < len(parent)
    return None


def load_observation_document(path):
    """读取 agent-immunity-probe 产出的完整观测文档。"""
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"观测文件无法读取: {Path(path).name}") from exc
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("观测文件必须是 schema_version=1 的对象")
    calls = data.get("calls")
    if not isinstance(calls, list) or not calls:
        raise ValueError("观测文件需要非空 calls 列表")
    effects = data.get("effects", [])
    if not isinstance(effects, list) or any(not isinstance(item, dict) for item in effects):
        raise ValueError("观测文件的 effects 必须是对象列表")
    if any("truncated" not in entry for entry in effects):
        raise ValueError("观测文件缺少快照完整性标记 truncated，请重新采集")
    return data


def load_observations(path):
    """按调用 id 索引观测记录。"""
    return _index_calls(load_observation_document(path)["calls"])


def _index_calls(calls):
    indexed = {}
    for entry in calls:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError("观测文件的每个调用都需要字符串 id")
        if not entry["id"].strip() or entry["id"] in indexed:
            raise ValueError("观测调用 id 必须非空且唯一")
        if not isinstance(entry.get("shape", {}), dict):
            raise ValueError("观测调用的 shape 必须是对象")
        indexed[entry["id"]] = entry
    return indexed


_JSON_TYPES = {dict: "object", list: "array", str: "string", bool: "boolean",
               int: "number", float: "number", type(None): "null"}


def _ignore_paths(patterns):
    # 历史配置中的 $ 是普通字段名。根位置仅用于展示，不能借此忽略整个返回。
    return {('["$"]' + p[1:]) if p == "$" or p.startswith(("$.", "$[")) else p for p in patterns}


def _member_path(parent, key):
    # 点号仍用于常规成员和数组下标。括号中的 JSON 字符串保留复杂键的准确边界。
    if not key or any(c in key for c in ".[]") or (parent is None and key == "$"):
        return (parent or "") + "[" + json.dumps(key, ensure_ascii=False) + "]"
    return parent + "." + key if parent is not None else key


def _json_fields(document, ignored):
    """直接遍历观测保存的 JSON，避免从有歧义的点号路径反向取值。"""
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
    # v1 探针把纯文本和合法的 JSON null 都存成 json: null，原始文本可区分二者。
    if document is not None or (isinstance(text, str) and text.strip() == "null"):
        return _json_fields(document, ignored)
    shape = record.get("shape") or {}
    if isinstance(text, str) and (shape == {"text": "string"} or (raw_only and not shape)):
        fields = {"$": ("text", _MISSING)}
        if "text" not in ignored:
            fields["text"] = ("string", text)
        return fields
    # 早期 shape 用空路径记根标量，其余路径中的 $ 是普通成员。缺少原 JSON 时只能核对类型。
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
    """字段增删、类型和值使用同一组报告代码；根位置只在有可比较的文档时使用。"""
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
            # 旧报告用字段增删表示纯文本和 JSON 的切换；同名字段无法表达切换时才补根类型。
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
    """比较两份观测：字段增删、类型变化、取值变化与调用集合差异。"""
    changes = []

    def add(kind, call, path=None, **extra):
        entry = {"kind": kind, "call": call, "message": OBSERVATION_MESSAGES[kind]}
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
    """报告里只放短预览；观测文件本身可能含真实数据。"""
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "…"


def load_expectations(path):
    """读取业务断言以及分别用于文本与结构化结果的忽略路径。"""
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"断言文件无法读取: {Path(path).name}") from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("断言文件必须是 version=1 的对象")
    unknown = set(data) - {"version", "ignore", "ignore_structured", "expect", "forbid_effects", "note"}
    if unknown:
        raise ValueError(f"断言文件含不支持的字段: {', '.join(sorted(unknown))}")
    paths = {}
    for key in ("ignore", "ignore_structured", "forbid_effects"):
        entries = data.get(key, [])
        if not isinstance(entries, list) or any(not isinstance(item, str) or not item for item in entries):
            raise ValueError(f"{key} 必须是非空字符串列表")
        paths[key] = entries
    expect = data.get("expect", [])
    if not isinstance(expect, list):
        raise ValueError("expect 必须是列表")
    for index, item in enumerate(expect):
        if not isinstance(item, dict):
            raise ValueError(f"expect 第 {index + 1} 项必须是对象")
        extra = set(item) - {"id", "path", "equals", "exists", "contains", "decision", "note"}
        if extra:
            raise ValueError(f"expect 第 {index + 1} 项含不支持的字段: {', '.join(sorted(extra))}")
        if not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError(f"expect 第 {index + 1} 项缺少字符串 id")
        if not {"contains", "decision", "equals", "exists"}.intersection(item):
            raise ValueError(f"expect 第 {index + 1} 项需要 path 与 equals 或 exists，也可以使用 contains 或 decision")
        for key in ("contains", "decision"):
            if key in item and (not isinstance(item[key], str) or not item[key]):
                raise ValueError(f"expect 第 {index + 1} 项的 {key} 必须是非空字符串")
        if "exists" in item:
            if type(item["exists"]) is not bool or "equals" in item:
                raise ValueError(f"expect 第 {index + 1} 项的 exists 必须是布尔值，且不能与 equals 同时使用")
            if not isinstance(item.get("path"), str) or not all(item["path"].split(".")):
                raise ValueError(f"expect 第 {index + 1} 项的 exists 需要非空 path，各段不能为空")
        elif ("path" in item) != ("equals" in item) or ("path" in item and not isinstance(item["path"], str)):
            raise ValueError(f"expect 第 {index + 1} 项需要同时指定字符串 path 和 equals")
    return {**paths, "expect": expect}


def _relative_effect_path(value):
    """统一解释两种平台的快照分隔符，不依据当前机器的文件系统解析。"""
    path = PurePosixPath(value.replace("\\", "/"))
    if not path.parts or path.is_absolute() or PureWindowsPath(value).drive or ".." in path.parts:
        raise ValueError("副作用路径须相对监控目录，不能指向根目录或包含父目录跳转")
    return path


def check_forbidden_effects(effects, forbidden):
    """副作用验收：被禁止的路径不得出现在任何一次快照差异里。"""
    if forbidden and not effects:
        return [{"reason": "禁止路径断言缺少文件快照，请用 --watch 重新采集观测"}]
    failures = []
    prefixes = [_relative_effect_path(item) for item in forbidden]
    for entry in effects:
        if (not isinstance(entry.get("root"), str) or not entry["root"]
                or entry.get("mode", "metadata") not in ("metadata", "sha256")
                or type(entry.get("truncated", False)) is not bool
                or any(not isinstance(entry.get(k), list)
                       or any(not isinstance(p, str) or not p for p in entry[k])
                       for k in ("created", "modified", "removed"))):
            failures.append({"reason": "文件快照缺少有效的监控目录、比较方式或变更列表"})
            continue
        if entry.get("truncated") or "incomplete" in entry:
            failures.append({"reason": "文件快照被截断或不完整，请检查监控范围和读取权限",
                             "root": entry.get("root")})
            continue
        for kind in ("created", "modified", "removed"):
            for path in entry.get(kind) or []:
                normalized = _relative_effect_path(path)
                if any(normalized.is_relative_to(item) for item in prefixes):
                    failures.append({"root": entry.get("root"), "path": path,
                                     "kind": kind, "reason": "被禁止的路径发生了变化"})
    return failures


def _json_equal(left, right):
    """JSON 数值可跨整数和浮点比较，但布尔值不能等同于 0 或 1。"""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(x, y) for x, y in zip(left, right, strict=True))
    return left == right


def _check_plan(calls, planned, expectations, label):
    """独立核对每侧与原调用清单，防止两份观测以相同方式漏跑或失败。"""
    failures = []
    if list(calls) != [item["id"] for item in planned]:
        failures.append({"reason": label + "的调用集合或顺序与清单不符"})
    for item in planned:
        key = item["id"]
        record = calls.get(key)
        if record is None:
            continue
        if (record.get("tool") != item["tool"]
                or not _json_equal(record.get("arguments"), item.get("arguments", {}))):
            failures.append({"call": key, "reason": label + "的工具或参数与清单不符"})
        decision = record.get("decision")
        if decision == "PASS":
            if record.get("is_error") is not False:
                failures.append({"call": key, "reason": label + "中代理已放行，但上游调用未成功"})
        elif (not isinstance(decision, str) or not decision.strip() or record.get("is_error") is not True
              or not any(check["id"] == key and check.get("decision") == decision for check in expectations)):
            failures.append({"call": key, "reason": label + "缺少有效判定或未按预期拒绝"})
    return failures


def check_expectations(calls, expectations):
    """逐条核对断言；失败项直接判错，不做猜测。"""
    failures = []
    for item in expectations:
        call_id = item["id"]
        record = calls.get(call_id)
        if record is None:
            failures.append({"call": call_id, "reason": "观测里没有这个调用"})
            continue
        if "contains" in item and (not isinstance(record.get("text"), str) or item["contains"] not in record["text"]):
            failures.append({"call": call_id, "reason": "返回文本不含期望片段", "expected": item["contains"]})
        if "decision" in item:
            actual_decision = record.get("decision")
            if actual_decision is None:
                failures.append({"call": call_id, "reason": "该观测未经过代理，没有判定码",
                                 "expected": item["decision"]})
            elif actual_decision != item["decision"]:
                failures.append({"call": call_id, "reason": "判定码不符",
                                 "expected": item["decision"], "actual": actual_decision})
        if "exists" in item:
            present = _field_present(record, item["path"])
            if present is not item["exists"]:
                reason = ("无法判断字段是否存在，请核对调用结果、父路径和数组下标" if present is None
                          else "字段存在性与期望不符")
                failures.append({"call": call_id, "path": item["path"], "reason": reason,
                                 "expected": item["exists"], "actual": present})
        if "equals" not in item:
            continue
        actual = _value_at(record.get("json"), item["path"])
        if actual is _MISSING:
            failures.append({"call": call_id, "path": item["path"], "reason": "返回里没有该路径"})
        elif not _json_equal(actual, item["equals"]):
            failures.append({"call": call_id, "path": item["path"], "reason": "返回值与期望不符",
                             "expected": _preview(item["equals"]), "actual": _preview(actual)})
    return failures


def verdict(baseline, upgraded, changes):
    """升级后是否仍可交付：错误优先，其次是 doctor 复核项与目录变化。"""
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
        raise ValueError("无法读取目录快照。" + doctor.input_file_hint(option, path, error)) from None
    except doctor.INPUT_ERRORS:
        raise ValueError(f"{option} 必须是完整的 UTF-8 tools/list 目录快照") from None


def run(policy_path, old_catalog_path, new_catalog_path,
        old_observations=None, new_observations=None, expectations=None, *, candidate_policy=None,
        require_evidence=False, planned_calls=None):
    if planned_calls is not None and (old_observations is None or new_observations is None):
        raise ValueError("核对调用清单需要新旧两份观测")
    if require_evidence and new_observations is None:
        raise ValueError("--require-evidence 必须同时提供 --new-observations")
    if new_observations is None and (old_observations is not None or expectations is not None):
        raise ValueError("比较观测或核对断言需要 --new-observations")
    old_catalog = _load_catalog(old_catalog_path, "--old-catalog")
    new_catalog = _load_catalog(new_catalog_path, "--new-catalog")
    changes = catalog_drift(old_catalog, new_catalog)
    # 缓存只活到本次演练结束，后续演练仍会读取用户最新的策略。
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
            # 权限收紧也可能破坏旧客户端。只比较代理公开的输入，不带出本地授权值。
            before = {key: spec.input_schema() for key, spec in original.tools.items()}
            after = {key: spec.input_schema() for key, spec in proposed.tools.items()}
            policy_changes = catalog_drift(before, after)
            for change in policy_changes:
                del change["message"]  # 上游变化的提示不适用于本地策略。

    observation_report = None
    failures = []
    if new_observations is not None:
        spec = expectations or {"ignore": [], "expect": []}
        structured_ignores = spec.get("ignore_structured", [])
        # 只给新版观测时做单版本断言（例如升级后核对"该被拒的确实被拒了"）。
        before = {}
        evidence = {}
        if old_observations is not None:
            previous = load_observation_document(old_observations)
            before = _index_calls(previous["calls"])
            evidence["old"] = check_evidence(previous, old_catalog, current)
            if planned_calls is not None:
                failures.extend(_check_plan(before, planned_calls, spec["expect"], "旧观测"))
            # 两侧已有的快照都须完整；禁止路径断言只适用于新版。
            for failure in check_forbidden_effects(previous.get("effects", []), []):
                failures.append({**failure, "reason": "旧观测：" + failure["reason"]})
        document = load_observation_document(new_observations)
        after = _index_calls(document["calls"])
        evidence["new"] = check_evidence(document, new_catalog, proposed)
        if planned_calls is not None:
            failures.extend(_check_plan(after, planned_calls, spec["expect"], "新观测"))
        upstream = document.get("upstream")
        proxied = isinstance(upstream, dict) and upstream.get("proxied") is True
        # 仅在记录有效时比较输出。工具、参数和调用顺序均会影响有状态的策略判定。
        observation_changes_list = []
        if old_observations is not None and all(item["status"] != "invalid" for item in evidence.values()):
            observation_changes_list = observation_changes(before, after, spec["ignore"], structured_ignores)
            if all(item["status"] == "matched" for item in evidence.values()):
                if list(before) != list(after):
                    failures.append({"reason": "两份观测的调用集合或执行顺序不同"})
                for key in sorted(before.keys() & after.keys()):
                    if (before[key]["tool"] != after[key]["tool"]
                            or not _json_equal(before[key]["arguments"], after[key]["arguments"])):
                        failures.append({"call": key, "reason": "相同调用 ID 对应的工具或参数不同"})
        failures.extend(check_expectations(after, spec["expect"]))
        if not proxied and any("decision" in item for item in spec["expect"]):
            failures.append({"reason": "观测未经过代理，不能验证策略判定码"})
        for side, result in evidence.items():
            label = "旧观测" if side == "old" else "新观测"
            if result["status"] in ("invalid", "mismatch") or (require_evidence and result["status"] == "missing"):
                failures.append({"reason": label + "：" + result["reason"]})
            elif require_evidence and result.get("scope") != "proxy_visible":
                failures.append({"reason": label + "必须来自使用对应策略的代理会话"})
        for failure in check_forbidden_effects(document.get("effects", []), spec.get("forbid_effects", [])):
            failures.append({**failure, "reason": "新观测：" + failure["reason"]})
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
        # 判定从拒绝变成放行是安全回退，必须判错而不是只提示复核。
        if any(change["kind"] == "DECISION_CHANGED" and change["after"] == "PASS"
               and change["before"] != "PASS" for change in observation_changes_list):
            failures.append({"reason": "同一次调用从被拒变为放行，属于安全回退"})

    status = "error" if failures else verdict(baseline, candidate or upgraded, changes)
    # 旧策略不兼容而候选已修复时，仍需人工确认迁移，不能静默放行。
    if candidate is not None and (upgraded["status"] != "pass" or policy_changes) and status == "pass":
        status = "review"
    not_measured = ["语义变化", "真实业务结果"]
    if old_observations is None:
        not_measured.insert(0, "输出结构变化")
    if observation_report is None or not observation_report["effects"]:
        not_measured.append("副作用是否发生（未提供 --watch 快照）")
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
        not_measured.append("旧客户端的所有调用是否仍可用")
    if observation_report is not None:
        report["observations"] = observation_report
        for side, result in observation_report["evidence"].items():
            label = "旧观测" if side == "old" else "新观测"
            if result["status"] != "matched":
                not_measured.append(label + "与策略、目录的一致性未确认")
            elif result["scope"] == "direct":
                not_measured.append(label + "的策略执行情况（直连）")
            else:
                not_measured.append(label + "中代理隐藏或改写前的上游目录")
    return report


def _write_report(args, payload):
    # 允许更新已有报告，但不能把报告覆盖到本次输入，包括符号链接与硬链接别名。
    inputs = (args.policy, args.candidate_policy, args.old_catalog, args.new_catalog,
              args.old_observations, args.new_observations, args.expect)
    target = args.output
    try:
        destination = target.resolve()
        for source in inputs:
            if source is not None and (destination == source.resolve() or
                                       (target.exists() and source.exists() and target.samefile(source))):
                raise ValueError("--output 不能覆盖策略、目录快照、观测或断言文件")
        write_atomic(destination, (payload + "\n").encode("utf-8"))
    except (OSError, RuntimeError):
        raise ValueError("无法写入 --output，请检查报告路径和写入权限") from None


class _DrillParser(argparse.ArgumentParser):
    def error(self, message):
        # 只有完成比较且需要人工复核的报告才返回 2。
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: {message}\n本次未写入报告，请勿使用已有报告作为本次结果。\n")


def display_result(report, as_json, saved):
    """两个升级入口都要在终端输出完成后才返回验收结论。"""
    try:
        print_report(report, as_json)
        sys.stdout.flush()
    except (OSError, ValueError) as error:
        if isinstance(error, OSError) and sys.stdout is sys.__stdout__:
            # 真实管道写入失败时避免解释器退出再刷新一次，覆盖约定的失败码。
            with suppress(OSError, ValueError):
                sys.stdout.close()
        print(f"无法输出升级验收结果。{saved}", file=sys.stderr)
        return 1
    return EXIT_CODES[report["status"]]


def main(argv=None):
    configure_cli_output(argv)
    parser = _DrillParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", required=True, type=Path, help="升级前已验收的本地策略")
    parser.add_argument("--candidate-policy", type=Path, help="可选，核对候选策略与新快照，并与原策略比较授权")
    parser.add_argument("--old-catalog", required=True, type=Path, help="升级前的 tools/list 快照")
    parser.add_argument("--new-catalog", required=True, type=Path, help="升级后的 tools/list 快照")
    parser.add_argument("--old-observations", type=Path, help="升级前的调用观测（agent-immunity-probe）")
    parser.add_argument("--new-observations", type=Path, help="升级后的调用观测（agent-immunity-probe）")
    parser.add_argument("--require-evidence", action="store_true", help="要求每份观测与对应生效策略和代理可见目录匹配")
    parser.add_argument("--expect", type=Path, help="业务断言与忽略路径")
    parser.add_argument("--output", type=Path, help="把完整报告写入该文件")
    parser.add_argument("--json", action="store_true", help="输出适合 CI 使用的 JSON")
    args = parser.parse_args(argv)

    if args.old_observations is not None and args.new_observations is None:
        parser.error("--old-observations 需要同时提供 --new-observations")
    if args.expect is not None and args.new_observations is None:
        parser.error("--expect 必须与观测一起使用")
    try:
        expectations = load_expectations(args.expect) if args.expect else None
        report = run(args.policy, args.old_catalog, args.new_catalog,
                     args.old_observations, args.new_observations, expectations, candidate_policy=args.candidate_policy,
                     require_evidence=args.require_evidence)
        if args.output:
            _write_report(args, json.dumps(report, ensure_ascii=True, sort_keys=True))
    except ValueError as error:
        parser.exit(1, f"升级比较中止：{error}\n本次未写入报告，请勿使用已有报告作为本次结果。\n")
    except (OSError, RuntimeError):
        parser.exit(1, "升级比较中止，请检查输入文件和运行环境。本次未写入报告，请勿使用已有报告作为本次结果。\n")
    saved = "本次报告已写入 --output。" if args.output else "本次未写入报告。"
    return display_result(report, args.json, saved)


def print_report(report, as_json=False):
    """让离线演练和实际升级验收使用同一份展示逻辑。"""
    if as_json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        total = len(report["changes"]) + len(report.get("policy_changes") or [])
        print(f"{report['status'].upper()}  升级漂移演练；变化条目 {total}")
        checks = [("baseline", "升级前"), ("upgraded", "升级后")]
        if "candidate" in report:
            checks = [("baseline", "原策略与旧快照"), ("upgraded", "原策略与新快照"), ("candidate", "候选策略与新快照")]
        for name, label in checks:
            findings = report[name]["findings"]
            codes = sorted({finding["code"] for finding in findings}) or ["无"]
            print(f"  {label} doctor：{report[name]['status']}，"
                  f"隐藏工具 {report[name]['hidden_tools']}，发现 {', '.join(codes)}")
            if "candidate" in report:
                for issue in findings:
                    fields = [json.dumps(issue[key], ensure_ascii=True) for key in ("tool", "field") if key in issue]
                    print("    " + " ".join([issue["code"], *fields, issue["message"]]))
        if "candidate" in report and report["upgraded"]["status"] == "error" and report["candidate"]["status"] != "error":
            print("  候选策略未再报告体检错误，请复核授权、旧调用和实际业务结果。")
        if "candidate" in report and report["policy_changes"] is None:
            print("  未能比较两份策略的客户端输入声明。")
        for key, title in (("changes", "上游或观测"), ("policy_changes", "本地策略公开输入")):
            for change in report.get(key) or []:
                location = change.get("field") or change.get("path") or ""
                subject = change.get("tool") or change.get("call") or ""
                labels = [json.dumps(value, ensure_ascii=True) for value in (subject, location) if value]
                source = title
                if change.get("source") == "structured":
                    source = "structuredContent"
                elif "call" in change and "path" in change:
                    source = "返回文本"
                print(f"  - {source} " + " ".join([change["kind"], *labels]))
        observations = report.get("observations")
        if observations is not None:
            print(f"  观测调用 {len(observations['calls'])} 个，"
                  f"文本忽略路径 {len(observations['ignored_paths'])} 条，"
                  f"结构化忽略路径 {len(observations.get('ignored_structured_paths', []))} 条，"
                  f"断言失败 {len(observations['expectation_failures'])} 条")
            for side, result in observations["evidence"].items():
                label = "旧观测" if side == "old" else "新观测"
                scope = {"direct": "直连目录", "proxy_visible": "代理可见目录与策略"}.get(result.get("scope"), "")
                print(f"  {label}证据 {result['status']} {scope}".rstrip())
            for failure in observations["expectation_failures"]:
                # 副作用类失败没有 call，用 root/kind 定位。
                subject = " ".join(str(failure[key]) for key in ("call", "root", "path", "kind")
                                   if failure.get(key))
                print(f"  ! 失败 {subject}：{failure['reason']}".replace("  ", " "))
        print("  未测量：" + "、".join(report["not_measured"]))


if __name__ == "__main__":
    sys.exit(main())
