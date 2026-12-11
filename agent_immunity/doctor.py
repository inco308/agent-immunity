"""Check a local policy and an optional upstream tools/list snapshot before starting the proxy."""
import json
from pathlib import Path

from ._cli_language import CLIParser, cli_command, msg
from .core.policy import (UNSUPPORTED_VERSION_HINT, Policy, PolicyError, PolicyFieldError,
                          UnsupportedPolicyVersion, contained, file_roots_expanded, resolved, strict_json, version_hint)
from .core.taint_tracker import DEFAULT_FIELDS


_HELP_ZH = """在启动代理前，离线检查本地策略以及可选的上游 tools/list 快照。"""


MESSAGES = {
    "POLICY_INVALID": "无法加载策略。请确认文件可读、UTF-8 JSON 完整且键名唯一，再检查整数 version、策略字段和工作目录。",
    "POLICY_VERSION_UNSUPPORTED": UNSUPPORTED_VERSION_HINT,
    "POLICY_TOOL_ADDED": "候选策略新增了此工具，请核对其声明的能力。",
    "POLICY_CAPABILITIES_ADDED": "候选策略为已有工具新增了能力，请核对用途和授权边界。",
    "POLICY_CAPABILITIES_REMOVED": "候选策略保留了此工具，但撤回了部分能力声明，代理可能因此跳过相应检查。请确认上游已移除对应行为。",
    "POLICY_FILE_ROOTS_EXPANDED": "此工具仍受检查的路径字段允许原授权目录之外的位置，请核对两份策略的 roots 与 workspace。",
    "POLICY_NETWORK_ORIGINS_EXPANDED": "此工具仍受检查的 URL 字段允许原策略范围之外的网络目标，请核对两份策略的 origins。",
    "POLICY_EXEC_ARGUMENTS_ADDED": "候选策略为保留执行能力的工具新增了执行白名单条目；条目内容不回显，请核对两份策略的 allowed_arguments。",
    "POLICY_PATH_FIELDS_REDUCED": "此字段仍可传入，但候选策略不再检查其路径，请核对 path_fields。",
    "POLICY_URL_FIELDS_REDUCED": "此字段仍可传入，但候选策略不再检查其网络目标，请核对 url_fields。",
    "POLICY_SENSITIVE_FIELDS_REDUCED": "候选策略不再把此字段当作敏感字段，工具结果中的对应凭证不再被跟踪，请核对 sensitive_fields。",
    "POLICY_SENSITIVE_TEXT_DISABLED": "候选策略不再对该工具所有调用的顶层文本块进行整值跟踪，请核对 sensitive_text 与 sensitive_text_roots。",
    "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED": "候选策略缩小了文本整值跟踪的声明范围，请核对 sensitive_text_roots 与 path_fields。",
    "POLICY_PARAMETER_ADDED": "候选策略为此工具新增了参数，此前因含未授权字段被拒的调用现在可能被接受。",
    "POLICY_PARAMETER_TYPE_CHANGED": "候选策略改变了此参数的类型，可接受的取值集合随之变化。",
    "POLICY_REQUIRED_REDUCED": "候选策略不再要求此参数，此前因缺参被拒的调用现在可能被接受。",
    "POLICY_STATE_CHANGED": "候选策略改变了此工具映射到的状态名，状态约束的适用范围随之变化，请核对 state 与 transitions。",
    "POLICY_TRANSITIONS_EXPANDED": "候选策略的状态表比基线宽松：基线拒绝的状态转移现在被允许（基线有状态表而候选为空，等于放行全部转移）。",
    "POLICY_LIMITS_RAISED": "候选策略提高了此上限，请核对它放宽了哪一类资源约束。",
    "POLICY_WRITABLE": "策略文件落在此工具声明的写入根目录内。请将策略移到受保护的目录。",
    "EXEC_ARGUMENTS_INVALID": "请核对 allowed_arguments 中每组参数的必填项、类型、路径和网络目标。至少一组未通过本地检查。",
    "CATALOG_INVALID": "目录必须是完整的 UTF-8 tools/list 快照，工具名唯一，且没有后续分页。",
    "TOOL_HIDDEN": "快照包含所查工具，但本地策略未登记。请核对工具名和预期授权范围。",
    "TOOL_NOT_LISTED": "快照未列出所查工具。请核对工具名、上游版本和快照来源。",
    "TOOL_MISSING": "策略登记的工具没有出现在这份上游目录中。",
    "REQUIRED_MISMATCH": "上游要求一个本地输入描述没有要求的字段。",
    "FIELD_NOT_ACCEPTED": "本地公开了上游明确禁止的参数。",
    "TYPE_MISMATCH": "本地公开的参数类型超出上游声明的范围。",
    "SCHEMA_REVIEW": "上游含当前无法自动比较的约束，请核对原始 inputSchema。",
}
MESSAGES_EN = {
    "POLICY_INVALID": "Could not load the policy. Check read access, UTF-8 JSON, unique keys, the integer version, policy fields and workspace.",
    "POLICY_TOOL_ADDED": "The candidate policy adds this tool. Review its declared capabilities.",
    "POLICY_CAPABILITIES_ADDED": "The candidate adds capabilities to this tool. Review its purpose and authorized scope.",
    "POLICY_CAPABILITIES_REMOVED": "The candidate retains this tool but removes capabilities. The proxy may skip those checks. Confirm that the upstream no longer performs the corresponding operations.",
    "POLICY_FILE_ROOTS_EXPANDED": "A checked path field now permits locations outside the original roots. Compare roots and workspace in both policies.",
    "POLICY_NETWORK_ORIGINS_EXPANDED": "A checked URL field now permits network destinations outside the original scope. Compare origins in both policies.",
    "POLICY_EXEC_ARGUMENTS_ADDED": "The candidate adds allowlisted arguments to a tool that retains execute access. Compare allowed_arguments locally.",
    "POLICY_PATH_FIELDS_REDUCED": "This field is still accepted, but the candidate no longer checks it as a path. Review path_fields.",
    "POLICY_URL_FIELDS_REDUCED": "This field is still accepted, but the candidate no longer checks its network destination. Review url_fields.",
    "POLICY_SENSITIVE_FIELDS_REDUCED": "The candidate no longer tracks credentials in this result field. Review sensitive_fields.",
    "POLICY_SENSITIVE_TEXT_DISABLED": "The candidate no longer tracks whole top-level text blocks on every call to this tool. Review sensitive_text and sensitive_text_roots.",
    "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED": "The candidate narrows whole-text tracking. Review sensitive_text_roots and path_fields.",
    "POLICY_PARAMETER_ADDED": "The candidate accepts a new parameter for this tool. Calls previously denied for an unauthorized field may now pass.",
    "POLICY_PARAMETER_TYPE_CHANGED": "The candidate changes this parameter's type and the values it accepts.",
    "POLICY_REQUIRED_REDUCED": "The candidate no longer requires this parameter. Calls that omit it may now pass.",
    "POLICY_STATE_CHANGED": "The candidate changes this tool's state mapping. Review state and transitions to identify which checks apply.",
    "POLICY_TRANSITIONS_EXPANDED": "The candidate permits transitions denied by the baseline. An empty candidate table allows all transitions.",
    "POLICY_LIMITS_RAISED": "The candidate raises this limit. Review the affected resource constraint.",
    "POLICY_WRITABLE": "This tool can write to the policy file's location. Move the policy to a protected directory.",
    "EXEC_ARGUMENTS_INVALID": "At least one allowed_arguments entry fails the local checks. Review required fields, types, paths and network destinations.",
    "CATALOG_INVALID": "Provide a complete UTF-8 tools/list snapshot with unique tool names and no remaining pages.",
    "TOOL_HIDDEN": "The snapshot contains the requested tool, but the local policy does not register it. Check the name and intended permissions.",
    "TOOL_NOT_LISTED": "The requested tool is absent from the snapshot. Check the name, upstream version and snapshot source.",
    "TOOL_MISSING": "This tool is registered in the policy but missing from the upstream catalog.",
    "REQUIRED_MISMATCH": "The upstream requires a field that the local input schema makes optional or omits.",
    "FIELD_NOT_ACCEPTED": "The local schema exposes a parameter the upstream explicitly forbids.",
    "TYPE_MISMATCH": "The local schema permits parameter types outside the upstream declaration.",
    "SCHEMA_REVIEW": "The upstream uses constraints that cannot be compared automatically. Review its inputSchema.",
}
ANNOTATIONS = {"title", "description", "default", "examples", "$comment", "deprecated", "readOnly", "writeOnly"}
JSON_TYPES = {"null", "boolean", "object", "array", "number", "integer", "string"}
EXIT_CODES = {"pass": 0, "error": 1, "review": 2}
INPUT_ERRORS = (OSError, ValueError, TypeError, RecursionError, OverflowError)
COMPARISON_SCOPE = ("added_tools_capabilities_roots_origins_execute_allowlist_checked_fields_"
                    "parameters_state_transitions_and_limits")
NOT_COMPARED = [
    "output_untrusted：当前只写入污点标记，不参与任何判定",
    "工具描述与工具结果内容：策略不解释，代理也不清洗",
    "策略之外的上游行为：只比较两份策略的声明",
]
_NOT_COMPARED_EN = [
    "output_untrusted: recorded as a taint tag and not used in policy decisions",
    "Tool descriptions and results: the policy does not interpret them and the proxy does not sanitize them",
    "Upstream behavior outside policy declarations: this check compares the two policies only",
]

REVIEW_CODES = frozenset({
    "SCHEMA_REVIEW", "POLICY_TOOL_ADDED", "POLICY_CAPABILITIES_ADDED", "POLICY_CAPABILITIES_REMOVED",
    "POLICY_FILE_ROOTS_EXPANDED", "POLICY_NETWORK_ORIGINS_EXPANDED",
    "POLICY_EXEC_ARGUMENTS_ADDED", "POLICY_PATH_FIELDS_REDUCED", "POLICY_URL_FIELDS_REDUCED",
    "POLICY_SENSITIVE_FIELDS_REDUCED", "POLICY_SENSITIVE_TEXT_DISABLED", "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED",
    "POLICY_PARAMETER_ADDED", "POLICY_PARAMETER_TYPE_CHANGED",
    "POLICY_REQUIRED_REDUCED", "POLICY_STATE_CHANGED", "POLICY_TRANSITIONS_EXPANDED",
    "POLICY_LIMITS_RAISED",
})


def message_for(code):
    """Render a first-party diagnostic code at the point where it is reported."""
    if code == "POLICY_VERSION_UNSUPPORTED":
        return version_hint()
    return msg(MESSAGES_EN[code], MESSAGES[code])


def input_file_hint(option, path, error):
    """Describe how to correct an input option without printing path or exception values."""
    if isinstance(error, FileNotFoundError):
        return msg(
            f"File not found for {option}. Check the filename and the current working directory.",
            f"{option} 指定的文件不存在。请核对文件名和当前工作目录。")
    if isinstance(error, NotADirectoryError):
        return msg(
            f"Invalid parent directory for {option}. Check the directory hierarchy.",
            f"{option} 路径中的父目录无效。请核对目录层级。")
    if isinstance(error, PermissionError):
        # Opening a directory on Windows often raises PermissionError.
        try:
            directory = Path(path).is_dir()
        except OSError:
            directory = False
        if not directory:
            return msg(
                f"Permission denied reading the file for {option}. Check the file and its parent directories.",
                f"没有权限读取 {option} 指定的文件。请检查文件和父目录的访问权限。")
    elif not isinstance(error, IsADirectoryError):
        return msg(
            f"Could not read the file for {option}. Check its path and permissions.",
            f"无法读取 {option} 指定的文件。请检查文件路径和访问权限。")
    return msg(f"{option} points to a directory. Specify a JSON file.", f"{option} 指向目录。请指定具体的 JSON 文件。")


def read_catalog(path):
    with path.open("rb") as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError(msg("Catalog is too large", "目录过大"))
    result = strict_json(data.decode("utf-8"))
    if not isinstance(result, dict) or "nextCursor" in result or not isinstance(result.get("tools"), list):
        raise ValueError(msg("Incomplete catalog", "不是完整目录"))
    catalog = {}
    for tool in result["tools"]:
        if not isinstance(tool, dict):
            raise ValueError(msg("Invalid tool entry", "无效工具"))
        name, schema = tool.get("name"), tool.get("inputSchema")
        if not isinstance(name, str) or not name or name in catalog or not isinstance(schema, dict):
            raise ValueError(msg("Invalid tool name or input schema", "无效工具名称或输入描述"))
        if schema.get("type") != "object":
            raise ValueError(msg("Tool input requires an object schema", "工具输入需要对象类型"))
        catalog[name] = schema
    return catalog


def field_issue(local_type, remote):
    if remote is True:
        return None
    if remote is False:
        return "FIELD_NOT_ACCEPTED"
    if not isinstance(remote, dict) or "$ref" in remote or "$schema" in remote:
        return "SCHEMA_REVIEW"
    unknown = bool(remote.keys() - ANNOTATIONS - {"type"})
    if "type" not in remote:
        return "SCHEMA_REVIEW" if unknown else None
    types = remote["type"]
    types = [types] if isinstance(types, str) else types
    if (not isinstance(types, list) or not types or
            any(not isinstance(t, str) or t not in JSON_TYPES for t in types) or len(set(types)) != len(types)):
        return "SCHEMA_REVIEW"
    if local_type in types or (local_type == "integer" and "number" in types):
        return "SCHEMA_REVIEW" if unknown else None
    return "TYPE_MISMATCH"


def contract_issues(spec, schema):
    # Check whether the upstream accepts the inputs exposed to clients by the local policy.
    relevant = schema.keys() - ANNOTATIONS - {"type", "properties", "required", "additionalProperties"}
    # Recognize only the exact root dialect; compare supported constraints without resolving remote references.
    if schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema":
        relevant.discard("$schema")
    props = schema.get("properties", {})
    required = schema.get("required", [])
    extra = schema.get("additionalProperties", True)
    if (not isinstance(props, dict) or not isinstance(required, list) or
            any(not isinstance(k, str) for k in required) or len(set(required)) != len(required)
            or not isinstance(extra, (dict, bool))
            or any(not isinstance(value, (dict, bool)) for value in props.values())):
        yield "CATALOG_INVALID", None
        return
    if relevant:
        yield "SCHEMA_REVIEW", None
    if "$ref" in relevant or "$schema" in relevant:
        # The meaning of keywords alongside a reference depends on the dialect.
        return
    if set(required) - set(spec.required):
        yield "REQUIRED_MISMATCH", None
    for field, local_type in sorted(spec.parameters.items()):
        if field not in props and "patternProperties" in schema:
            # A pattern property can accept this field before additionalProperties applies.
            continue
        problem = field_issue(local_type, props.get(field, extra))
        if problem:
            yield problem, field


def tool_expansions(spec, old):
    """Yield (diagnostic code, field, capabilities, count) for changes that can relax checks.

    Removing capabilities can skip checks. Narrower roots or a shorter allowlist alone do not generate a finding.
    """
    added = spec.capabilities - old.capabilities
    if added:
        yield "POLICY_CAPABILITIES_ADDED", None, added, None
    removed = (old.capabilities - spec.capabilities) & {"read", "write", "execute", "network"}
    if removed:
        yield "POLICY_CAPABILITIES_REMOVED", None, removed, None
    retained = old.capabilities & spec.capabilities
    # validate_arguments checks path and URL fields even on compute-only tools.
    # Attach only shared capabilities to findings so field checks do not imply extra capabilities.
    file_capabilities = retained & {"read", "write"}
    network_capabilities = retained & {"network"}
    old_paths, paths = set(old.path_fields), set(spec.path_fields)
    old_urls, urls = set(old.url_fields), set(spec.url_fields)
    if old_paths & paths and file_roots_expanded(spec.roots, old.roots):
        yield "POLICY_FILE_ROOTS_EXPANDED", None, file_capabilities or None, None
    if old_urls & urls and not spec.origins.issubset(old.origins):
        yield "POLICY_NETWORK_ORIGINS_EXPANDED", None, network_capabilities or None, None
    if "execute" in retained:
        # Allowlist entries contain full argument objects. Report only their count to avoid exposing commands and paths.
        count = len(spec.allowed_arguments - old.allowed_arguments)
        if count:
            yield "POLICY_EXEC_ARGUMENTS_ADDED", None, {"execute"}, count
    # When a field remains accepted but is no longer checked, its handling is left to the upstream.
    for field in sorted(old_paths - paths):
        if field in spec.parameters:
            yield "POLICY_PATH_FIELDS_REDUCED", field, file_capabilities or None, None
    for field in sorted(old_urls - urls):
        if field in spec.parameters:
            yield "POLICY_URL_FIELDS_REDUCED", field, network_capabilities or None, None
    # The runtime matches result keys against the union of lowercased sensitive_fields and built-in names.
    # A name loses tracking only if it is absent from both sets.
    tracked = {field.lower() for field in spec.sensitive_fields} | DEFAULT_FIELDS
    lost = {}
    for field in old.sensitive_fields:
        lost.setdefault(field.lower(), field)
    for name, field in sorted(lost.items()):
        if name not in tracked:
            yield "POLICY_SENSITIVE_FIELDS_REDUCED", field, None, None
    # Whole-text tracking trims whitespace; tracking by key preserves it, which affects short matches.
    # Read paths are required. Covering every readable root therefore tracks every allowed call.
    roots = spec.sensitive_text_roots
    if not spec.sensitive_text and (not roots or file_roots_expanded(spec.roots, roots)):
        if old.sensitive_text:
            yield "POLICY_SENSITIVE_TEXT_DISABLED", "sensitive_text", None, None
        # A match in any path field triggers tracking; dropping a field can lose an existing trigger.
        elif old.sensitive_text_roots and (
                old_paths - paths or file_roots_expanded(old.sensitive_text_roots, roots)):
            yield "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED", "sensitive_text_roots", None, None
    for field in sorted(set(spec.parameters) - set(old.parameters)):
        yield "POLICY_PARAMETER_ADDED", field, None, None
    for field in sorted(set(spec.parameters) & set(old.parameters)):
        # Narrowing number to its integer subset does not expand access.
        if spec.parameters[field] != old.parameters[field] and not (
                old.parameters[field] == "number" and spec.parameters[field] == "integer"):
            yield "POLICY_PARAMETER_TYPE_CHANGED", field, None, None
    # Removing a required parameter entirely can still allow calls that previously omitted it.
    for field in sorted(set(old.required) - set(spec.required)):
        yield "POLICY_REQUIRED_REDUCED", field, None, None


def transition_expansions(old, new):
    """Return states with newly allowed transitions; an empty transitions table imposes no restrictions."""
    if not old:
        return []
    if not new:
        return [None]
    return [state for state in sorted(set(old) | set(new))
            if new.get(state, frozenset()) - old.get(state, frozenset())]


def deployment_issues(policy, path, supplied):
    """Check the final policy path and execution arguments during authoring or deployment."""
    for name, spec in sorted(policy.tools.items()):
        # A tool could overwrite the target file or replace a link leading to it.
        if "write" in spec.capabilities and any(contained(p, root) for root in spec.roots for p in (path, supplied)):
            yield "POLICY_WRITABLE", name
        if "execute" in spec.capabilities:
            for encoded in sorted(spec.allowed_arguments):
                try:
                    policy.validate_arguments(spec, strict_json(encoded))
                except INPUT_ERRORS:
                    yield "EXEC_ARGUMENTS_INVALID", name
                    break


def check(policy_path, catalog_path=None, *, baseline_path=None, tool=None):
    report, _, _ = _check(policy_path, catalog_path, baseline_path=baseline_path, tool=tool)
    return report


def _check(policy_path, catalog_path, *, baseline_path=None, tool=None, catalog=None,
           policy_option="--policy", baseline_option="--baseline", loader=None):
    """Accept preloaded catalogs so the same report never rereads a changing snapshot."""
    report = {
        "schema_version": 1, "scope": "policy" if catalog_path is None else "policy_and_catalog",
        "status": "pass", "registered_tools": 0, "hidden_tools": None, "findings": [],
    }

    if tool is not None:
        if catalog_path is None or not isinstance(tool, str) or not tool.strip():
            raise ValueError(msg(
                "Tool visibility requires --catalog and a nonempty --tool name",
                "查询工具可见性需要 --catalog 和非空的 --tool 名称"))
        report["tool_visibility"] = "unknown"

    comparing = baseline_path is not None
    if comparing:
        report["comparison"] = {"scope": COMPARISON_SCOPE, "status": "not_compared",
                                "not_compared": [msg(en, zh) for en, zh in zip(_NOT_COMPARED_EN, NOT_COMPARED, strict=True)]}

    def record(code, tool=None, field=None, detail=None, *, policy_role=None, capabilities=None, count=None):
        severity = "review" if code in REVIEW_CODES else "error"
        # Loader diagnostics identify a field without echoing argument, command or path values.
        entry = {"code": code, "severity": severity, "message": detail or message_for(code)}
        if tool is not None:
            entry["tool"] = tool
        if field is not None:
            entry["field"] = field
        if policy_role is not None:
            entry["policy_role"] = policy_role
        if capabilities is not None:
            entry["capabilities"] = sorted(capabilities)
        if count is not None:
            entry["count"] = count
        report["findings"].append(entry)
        if report["status"] != "error":
            report["status"] = severity

    policy_role = "candidate" if comparing else None
    policy = baseline = None
    load = loader or Policy.load
    try:
        supplied = Path(policy_path).absolute()
        path = resolved(supplied, strict=True)
        policy = load(path)
        report["registered_tools"] = len(policy.tools)
        if comparing:
            policy_role = "baseline"
            baseline = load(resolved(Path(baseline_path), strict=True))
    except UnsupportedPolicyVersion:
        # UnsupportedPolicyVersion is a subclass of PolicyError and must be handled first.
        record("POLICY_VERSION_UNSUPPORTED", field="version", policy_role=policy_role)
    except PolicyFieldError as error:
        record("POLICY_INVALID", error.tool, error.field, str(error), policy_role=policy_role)
    except (PolicyError, OSError) as error:
        # Policy.load wraps file errors; keep the original field diagnostics for other failures.
        cause = error if isinstance(error, OSError) else error.__cause__
        if isinstance(cause, OSError):
            option, source = (baseline_option, baseline_path) if policy_role == "baseline" else (policy_option, policy_path)
            detail = input_file_hint(option, source, cause)
        else:
            detail = str(error)
        record("POLICY_INVALID", detail=detail, policy_role=policy_role)
    except INPUT_ERRORS:
        record("POLICY_INVALID", policy_role=policy_role)
    if policy is None:
        return report, policy, baseline
    if baseline is not None:
        for name, spec in sorted(policy.tools.items()):
            old = baseline.tools.get(name)
            if old is None:
                record("POLICY_TOOL_ADDED", name, capabilities=spec.capabilities)
                continue
            for code, field, capabilities, count in tool_expansions(spec, old):
                record(code, name, field, capabilities=capabilities, count=count)
        # Without a baseline state table, the candidate can only add constraints.
        if baseline.transitions:
            for name, spec in sorted(policy.tools.items()):
                old = baseline.tools.get(name)
                if old is not None and spec.state != old.state:
                    record("POLICY_STATE_CHANGED", name)
        for state in transition_expansions(baseline.transitions, policy.transitions):
            record("POLICY_TRANSITIONS_EXPANDED", field=state)
        # max_events bounds retained history; policy decisions never consult it.
        for key in ("max_bytes", "max_secrets"):
            if getattr(policy, key) > getattr(baseline, key):
                record("POLICY_LIMITS_RAISED", field=key)
        report["comparison"]["status"] = "compared"
    for code, name in deployment_issues(policy, path, supplied):
        record(code, name)
    if catalog_path is not None:
        try:
            if catalog is None:
                catalog = read_catalog(Path(catalog_path))
        except OSError as error:
            record("CATALOG_INVALID", detail=input_file_hint("--catalog", catalog_path, error))
            return report, policy, baseline
        except INPUT_ERRORS:
            record("CATALOG_INVALID")
            return report, policy, baseline
        report["hidden_tools"] = len(catalog.keys() - policy.tools.keys())
        if tool is not None:
            # Check visibility by name and continue with the independent contract and baseline checks.
            if tool not in catalog:
                report["tool_visibility"] = "missing"
                if tool not in policy.tools:
                    record("TOOL_NOT_LISTED")
                # The registered-tool pass below reports TOOL_MISSING.
            elif tool not in policy.tools:
                report["tool_visibility"] = "hidden"
                record("TOOL_HIDDEN")
            else:
                report["tool_visibility"] = "visible"
        for name, spec in sorted(policy.tools.items()):
            if name not in catalog:
                record("TOOL_MISSING", name)
                continue
            for issue, field in contract_issues(spec, catalog[name]):
                record(issue, name, field)
    return report, policy, baseline


@cli_command
def main(argv=None):
    parser = CLIParser(description=msg(__doc__, _HELP_ZH))
    parser.add_argument("--policy", required=True, type=Path, help=msg("Local policy file", "本地策略文件"))
    parser.add_argument("--baseline", type=Path, help=msg(
        "Accepted baseline policy for comparing permissions and checks",
        "已验收的旧策略，用于核对授权放宽和可能失去的检查"))
    parser.add_argument("--catalog", type=Path, help=msg(
        "Complete tools/list snapshot captured from the upstream",
        "从原始上游采集的完整 tools/list 快照"))
    parser.add_argument("--tool", metavar="NAME", help=msg(
        "Check this exact tool name against the snapshot and policy; requires --catalog",
        "按完整快照与策略精确核对工具名，需同时提供 --catalog"))
    parser.add_argument("--json", action="store_true", help=msg("Print the JSON report for CI", "输出适合 CI 使用的 JSON"))
    args = parser.parse_args(argv)
    if args.tool is not None and (args.catalog is None or not args.tool.strip()):
        parser.error(msg(
            "Tool visibility requires --catalog and a nonempty --tool name",
            "查询工具可见性需要 --catalog 和非空的 --tool 名称"))
    report = check(args.policy, args.catalog, baseline_path=args.baseline, tool=args.tool)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        summary = msg(
            f"{report['status'].upper()}  Scope {report['scope']}, registered tools {report['registered_tools']}",
            f"{report['status'].upper()}  检查范围 {report['scope']}，策略登记工具数 {report['registered_tools']}")
        if report["hidden_tools"] is not None:
            summary += msg(f", hidden tools {report['hidden_tools']}", f"，隐藏工具数 {report['hidden_tools']}")
        if "tool_visibility" in report:
            summary += msg(
                f", requested tool visibility {report['tool_visibility']}",
                f"，所查工具可见性 {report['tool_visibility']}")
        print(summary)
        if report.get("tool_visibility") == "visible":
            print(msg(
                "The tool appears in both the snapshot and the policy. If it is still missing in the client, check the connected server, pagination and tool-list refresh.",
                "快照与策略均包含该工具。如客户端仍看不到，请核对连接的服务、分页和工具列表刷新情况。"))
        if "comparison" in report:
            if report["comparison"]["status"] == "not_compared":
                print(msg("Could not compare the two policies.", "两份策略未能完成对比。"))
            elif any(item["code"] in REVIEW_CODES for item in report["findings"]):
                print(msg("Some changes or constraints need review. See the findings below.", "发现需要审阅的变更或约束，请核对下方诊断。"))
            else:
                print(msg("No policy changes require review within the compared scope.", "在本次对比范围内未发现需要审阅的策略变更。"))
            print(msg(
                "Comparison covers tool names, capabilities, file roots, network destinations, execution allowlists, "
                "checked fields, parameters and required fields, states, transitions, max_bytes and max_secrets. "
                "Review retained tools that lose read, write, execute or network capabilities.",
                "对比范围包括工具名、声明能力、读写目录、网络目标、执行白名单、受检字段、参数与必填、状态与转移表、"
                  "max_bytes 和 max_secrets。保留工具但撤回读写、执行或联网能力声明时也需审阅。"))
            print(msg("Not compared: ", "未比较：") + msg("; ", "；").join(report["comparison"]["not_compared"]))
        for issue in report["findings"]:
            location = [json.dumps(issue[k], ensure_ascii=True) for k in ("tool", "field") if k in issue]
            if "policy_role" in issue:
                role = (msg("baseline policy", "基准策略") if issue["policy_role"] == "baseline"
                        else msg("candidate policy", "候选策略"))
                location.insert(0, role)
            if "capabilities" in issue:
                location.append(", ".join(issue["capabilities"]))
            if "count" in issue:
                location.append(msg(f"{issue['count']} entries", f"{issue['count']} 条"))
            print(" ".join([issue["code"], *location, issue["message"]]))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
