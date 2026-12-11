"""在启动代理前，离线检查本地策略以及可选的上游 tools/list 快照。"""
import argparse
import json
from pathlib import Path

from ._cli_encoding import configure_cli_output
from .core.policy import (UNSUPPORTED_VERSION_HINT, Policy, PolicyError, PolicyFieldError,
                          UnsupportedPolicyVersion, contained, file_roots_expanded, resolved, strict_json)
from .core.taint_tracker import DEFAULT_FIELDS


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
ANNOTATIONS = {"title", "description", "default", "examples", "$comment", "deprecated", "readOnly", "writeOnly"}
JSON_TYPES = {"null", "boolean", "object", "array", "number", "integer", "string"}
EXIT_CODES = {"pass": 0, "error": 1, "review": 2}
INPUT_ERRORS = (OSError, ValueError, TypeError, RecursionError, OverflowError)
COMPARISON_SCOPE = ("added_tools_capabilities_roots_origins_execute_allowlist_checked_fields_"
                    "parameters_state_transitions_and_limits")
# 明确写出没有比较的东西：读者不能把"通过"理解成"这些也没变"。
NOT_COMPARED = [
    "output_untrusted：当前只写入污点标记，不参与任何判定",
    "工具描述与工具结果内容：策略不解释，代理也不清洗",
    "策略之外的上游行为：只比较两份策略的声明",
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


def input_file_hint(option, path, error):
    """仅报告选项和修复方法，不回显本机路径或异常内容。"""
    if isinstance(error, FileNotFoundError):
        return f"{option} 指定的文件不存在。请核对文件名和当前工作目录。"
    if isinstance(error, NotADirectoryError):
        return f"{option} 路径中的父目录无效。请核对目录层级。"
    if isinstance(error, PermissionError):
        # Windows 打开目录时通常报告权限错误。
        try:
            directory = Path(path).is_dir()
        except OSError:
            directory = False
        if not directory:
            return f"没有权限读取 {option} 指定的文件。请检查文件和父目录的访问权限。"
    elif not isinstance(error, IsADirectoryError):
        return f"无法读取 {option} 指定的文件。请检查文件路径和访问权限。"
    return f"{option} 指向目录。请指定具体的 JSON 文件。"


def read_catalog(path):
    with path.open("rb") as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("目录过大")
    result = strict_json(data.decode("utf-8"))
    if not isinstance(result, dict) or "nextCursor" in result or not isinstance(result.get("tools"), list):
        raise ValueError("不是完整目录")
    catalog = {}
    for tool in result["tools"]:
        if not isinstance(tool, dict):
            raise ValueError("无效工具")
        name, schema = tool.get("name"), tool.get("inputSchema")
        if not isinstance(name, str) or not name or name in catalog or not isinstance(schema, dict):
            raise ValueError("无效工具名称或输入描述")
        if schema.get("type") != "object":
            raise ValueError("工具输入需要对象类型")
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
    # 比较客户端实际看到的本地输入描述与上游声明，方向是“本地公开的输入能否被上游接受”。
    relevant = schema.keys() - ANNOTATIONS - {"type", "properties", "required", "additionalProperties"}
    # 仅识别输入根上的精确方言标识，仍按现有子集核对各约束，不解析远程引用。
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
        # 引用的兄弟关键字在不同方言中语义不同。
        return
    if set(required) - set(spec.required):
        yield "REQUIRED_MISMATCH", None
    for field, local_type in sorted(spec.parameters.items()):
        if field not in props and "patternProperties" in schema:
            # 模式属性可能已经接纳该字段，此时 additionalProperties 不适用。
            continue
        problem = field_issue(local_type, props.get(field, extra))
        if problem:
            yield problem, field


def tool_expansions(spec, old):
    """已有工具相对基线的放宽项，产出 (诊断码, 字段名, 能力集合, 条数)。

    撤回能力声明可能让代理跳过检查。单纯收窄目录或删除白名单条目不产生诊断。
    """
    added = spec.capabilities - old.capabilities
    if added:
        yield "POLICY_CAPABILITIES_ADDED", None, added, None
    removed = (old.capabilities - spec.capabilities) & {"read", "write", "execute", "network"}
    if removed:
        yield "POLICY_CAPABILITIES_REMOVED", None, removed, None
    retained = old.capabilities & spec.capabilities
    # validate_arguments 按字段检查路径和 URL，即使工具只声明 compute 也会执行。
    # 仅用共同声明的能力补充诊断，避免把字段检查误报为工具具有相应能力。
    file_capabilities = retained & {"read", "write"}
    network_capabilities = retained & {"network"}
    old_paths, paths = set(old.path_fields), set(spec.path_fields)
    old_urls, urls = set(old.url_fields), set(spec.url_fields)
    if old_paths & paths and file_roots_expanded(spec.roots, old.roots):
        yield "POLICY_FILE_ROOTS_EXPANDED", None, file_capabilities or None, None
    if old_urls & urls and not spec.origins.issubset(old.origins):
        yield "POLICY_NETWORK_ORIGINS_EXPANDED", None, network_capabilities or None, None
    if "execute" in retained:
        # 白名单条目是完整参数对象，回显等于回显命令与路径；只报条数。
        count = len(spec.allowed_arguments - old.allowed_arguments)
        if count:
            yield "POLICY_EXEC_ARGUMENTS_ADDED", None, {"execute"}, count
    # 字段仍可被传入、却不再受对应检查时，取值交给上游自行决定。
    for field in sorted(old_paths - paths):
        if field in spec.parameters:
            yield "POLICY_PATH_FIELDS_REDUCED", field, file_capabilities or None, None
    for field in sorted(old_urls - urls):
        if field in spec.parameters:
            yield "POLICY_URL_FIELDS_REDUCED", field, network_capabilities or None, None
    # sensitive_fields 约束的是工具结果的键；运行时把它小写后与内置名单取并集，
    # 因此只有既不在候选策略里、也不在内置名单里的名字才算失去跟踪。
    tracked = {field.lower() for field in spec.sensitive_fields} | DEFAULT_FIELDS
    lost = {}
    for field in old.sensitive_fields:
        lost.setdefault(field.lower(), field)
    for name, field in sorted(lost.items()):
        if name not in tracked:
            yield "POLICY_SENSITIVE_FIELDS_REDUCED", field, None, None
    # 整块文本会先去掉首尾空白，按键提取的 text 保留原文，短值匹配并不等价。
    # 读取路径均为必填。若每个可读目录都在跟踪范围内，任何允许的调用都会触发跟踪。
    roots = spec.sensitive_text_roots
    if not spec.sensitive_text and (not roots or file_roots_expanded(spec.roots, roots)):
        if old.sensitive_text:
            yield "POLICY_SENSITIVE_TEXT_DISABLED", "sensitive_text", None, None
        # 任一字段命中即触发，丢失一个触发字段即可能漏掉原先跟踪的结果。
        elif old.sensitive_text_roots and (
                old_paths - paths or file_roots_expanded(old.sensitive_text_roots, roots)):
            yield "POLICY_SENSITIVE_TEXT_ROOTS_REDUCED", "sensitive_text_roots", None, None
    for field in sorted(set(spec.parameters) - set(old.parameters)):
        yield "POLICY_PARAMETER_ADDED", field, None, None
    for field in sorted(set(spec.parameters) & set(old.parameters)):
        # integer 是 number 的子集：本地收窄到 integer 仍是收窄。
        if spec.parameters[field] != old.parameters[field] and not (
                old.parameters[field] == "number" and spec.parameters[field] == "integer"):
            yield "POLICY_PARAMETER_TYPE_CHANGED", field, None, None
    # 即便整个参数已删除，原来因缺少它而被拒的调用也可能通过。
    for field in sorted(set(old.required) - set(spec.required)):
        yield "POLICY_REQUIRED_REDUCED", field, None, None


def transition_expansions(old, new):
    """基线拒绝、候选允许的状态转移来源状态；基线整表为空时不限制，候选整表为空等于放行全部。"""
    if not old:
        return []
    if not new:
        return [None]
    return [state for state in sorted(set(old) | set(new))
            if new.get(state, frozenset()) - old.get(state, frozenset())]


def deployment_issues(policy, path, supplied):
    """核对最终策略路径与执行参数。供已有策略体检和落盘前校验共用。"""
    for name, spec in sorted(policy.tools.items()):
        # 工具既可能覆盖目标文件，也可能替换通向该文件的链接。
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
    """演练可传入已解析的完整快照，避免同一份报告再次读取变化中的文件。"""
    report = {
        "schema_version": 1, "scope": "policy" if catalog_path is None else "policy_and_catalog",
        "status": "pass", "registered_tools": 0, "hidden_tools": None, "findings": [],
    }

    if tool is not None:
        if catalog_path is None or not isinstance(tool, str) or not tool.strip():
            raise ValueError("查询工具可见性需要 --catalog 和非空的 --tool 名称")
        report["tool_visibility"] = "unknown"

    comparing = baseline_path is not None
    if comparing:
        report["comparison"] = {"scope": COMPARISON_SCOPE, "status": "not_compared",
                                "not_compared": list(NOT_COMPARED)}

    def record(code, tool=None, field=None, detail=None, *, policy_role=None, capabilities=None, count=None):
        severity = "review" if code in REVIEW_CODES else "error"
        # detail 只使用加载器给出的诊断，不附带用户的参数、命令或路径值。
        entry = {"code": code, "severity": severity, "message": detail or MESSAGES[code]}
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
        # 版本问题必须先于 PolicyError 判定：它是 PolicyError 的子类。
        record("POLICY_VERSION_UNSUPPORTED", field="version", policy_role=policy_role)
    except PolicyFieldError as error:
        record("POLICY_INVALID", error.tool, error.field, str(error), policy_role=policy_role)
    except (PolicyError, OSError) as error:
        # Policy.load 会把文件读取失败包装成 PolicyError。保留策略字段本身的诊断。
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
        # 基线没有状态表时任何状态名都不影响判定，候选策略只能收紧，不会放宽。
        if baseline.transitions:
            for name, spec in sorted(policy.tools.items()):
                old = baseline.tools.get(name)
                if old is not None and spec.state != old.state:
                    record("POLICY_STATE_CHANGED", name)
        for state in transition_expansions(baseline.transitions, policy.transitions):
            record("POLICY_TRANSITIONS_EXPANDED", field=state)
        # max_events 只决定内存里保留多少条事件，没有任何判定读它；提高它不授予任何权限。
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
            # 只比较名称是否在两边出现。继续核对全部工具，保留独立的契约和基线诊断。
            if tool not in catalog:
                report["tool_visibility"] = "missing"
                if tool not in policy.tools:
                    record("TOOL_NOT_LISTED")
                # 已登记的缺失工具会在下方统一报告 TOOL_MISSING。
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


def main(argv=None):
    configure_cli_output(argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True, type=Path, help="本地策略文件")
    parser.add_argument("--baseline", type=Path, help="已验收的旧策略，用于核对授权放宽和可能失去的检查")
    parser.add_argument("--catalog", type=Path, help="从原始上游采集的完整 tools/list 快照")
    parser.add_argument("--tool", metavar="NAME", help="按完整快照与策略精确核对工具名，需同时提供 --catalog")
    parser.add_argument("--json", action="store_true", help="输出适合 CI 使用的 JSON")
    args = parser.parse_args(argv)
    if args.tool is not None and (args.catalog is None or not args.tool.strip()):
        parser.error("查询工具可见性需要 --catalog 和非空的 --tool 名称")
    report = check(args.policy, args.catalog, baseline_path=args.baseline, tool=args.tool)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        summary = f"{report['status'].upper()}  检查范围 {report['scope']}，策略登记工具数 {report['registered_tools']}"
        if report["hidden_tools"] is not None:
            summary += f"，隐藏工具数 {report['hidden_tools']}"
        if "tool_visibility" in report:
            summary += f"，所查工具可见性 {report['tool_visibility']}"
        print(summary)
        if report.get("tool_visibility") == "visible":
            print("快照与策略均包含该工具。如客户端仍看不到，请核对连接的服务、分页和工具列表刷新情况。")
        if "comparison" in report:
            if report["comparison"]["status"] == "not_compared":
                print("两份策略未能完成对比。")
            elif any(item["code"] in REVIEW_CODES for item in report["findings"]):
                print("发现需要审阅的变更或约束，请核对下方诊断。")
            else:
                print("在本次对比范围内未发现需要审阅的策略变更。")
            print("对比范围包括工具名、声明能力、读写目录、网络目标、执行白名单、受检字段、参数与必填、状态与转移表、"
                  "max_bytes 和 max_secrets。保留工具但撤回读写、执行或联网能力声明时也需审阅。")
            print("未比较：" + "；".join(report["comparison"]["not_compared"]))
        for issue in report["findings"]:
            location = [json.dumps(issue[k], ensure_ascii=True) for k in ("tool", "field") if k in issue]
            if "policy_role" in issue:
                location.insert(0, "基准策略" if issue["policy_role"] == "baseline" else "候选策略")
            if "capabilities" in issue:
                location.append(", ".join(issue["capabilities"]))
            if "count" in issue:
                location.append(f"{issue['count']} 条")
            print(" ".join([issue["code"], *location, issue["message"]]))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
