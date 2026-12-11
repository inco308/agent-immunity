"""Collect explicit grants offline for tools already validated by the draft generator."""
import json

from ._cli_language import msg
from .core.policy import CAPABILITIES, Policy, PolicyFieldError, resolved, strict_json
from .doctor import INPUT_ERRORS, deployment_issues, message_for


class GuidanceError(ValueError):
    """A user-facing diagnostic that excludes input values and raw exception messages."""


def _fields(key, spec):
    if any("," in name or name != name.strip() for name in spec["parameters"]):
        raise GuidanceError(msg(
            "A parameter name contains a comma or surrounding whitespace. Configure it manually in a "
            "noninteractive draft.",
            "参数名含逗号或首尾空格，请改用非交互草稿手动配置。"))
    names = [name.strip() for name in input(msg(
        "{key} (required string parameter names, separated by commas): ",
        "{key}（必填字符串参数名，多个用逗号分隔）：").format(key=key)).split(",")]
    if (len(names) != len(set(names)) or
            any(name not in spec["required"] or spec["parameters"][name] != "string" for name in names)):
        raise GuidanceError(msg(
            "Choose distinct required string parameters for {key}.",
            "{key} 只能选择不重复的必填字符串参数。").format(key=key))
    return names


def _scope(prompt):
    value = input(prompt)
    if not value.strip() or value != value.strip():
        raise GuidanceError(msg(
            "Enter a directory or network origin without leading or trailing whitespace.",
            "目录或网络目标不能为空或带有首尾空白。"))
    return value


def _authorize(spec, caps):
    result = dict(spec, capabilities=sorted(caps))
    if caps & {"read", "write"}:
        result["path_fields"] = _fields("path_fields", spec)
        result["roots"] = [_scope(msg(
            "One existing directory to allow (relative to workspace): ",
            "允许访问的一个现有目录（相对 workspace）："))]
    if "network" in caps:
        result["url_fields"] = _fields("url_fields", spec)
        if set(result["url_fields"]).intersection(result.get("path_fields", [])):
            raise GuidanceError(msg(
                "A parameter cannot serve as both a file path and a network origin.",
                "同一参数不能同时用作文件路径和网络目标。"))
        result["origins"] = [_scope(msg(
            "One allowed HTTP(S) origin (scheme, host and optional port): ",
            "允许的一个 HTTP(S) 来源（协议、主机、可选端口）："))]
    if "execute" in caps:
        raw = input(msg(
            "One complete JSON argument object to allow for execution (stored in plaintext, omit credentials): ",
            "允许执行的一组完整 JSON 参数（明文保存，请勿包含凭证）："))
        try:
            item = strict_json(raw)
        except INPUT_ERRORS as exc:
            raise GuidanceError(msg(
                "Execution arguments must be a JSON object with unique keys.",
                "执行参数必须是键名唯一的 JSON 对象。")) from exc
        if not isinstance(item, dict):
            raise GuidanceError(msg("Execution arguments must be a complete JSON object.", "执行参数必须是完整的 JSON 对象。"))
        result["allowed_arguments"] = [item]
    return result


def _validate(data, destination):
    supplied = destination.absolute()
    try:
        path = resolved(supplied)
        policy = Policy.from_dict(data, path.parent)
    except PolicyFieldError as exc:
        raise GuidanceError(str(exc)) from exc
    except INPUT_ERRORS as exc:
        raise GuidanceError(msg(
            "Check that the workspace exists, execution arguments are valid and the output directory is "
            "accessible.",
            "请检查工作区是否存在、执行参数是否合法，以及输出目录是否可访问。")) from exc
    for code, name in deployment_issues(policy, path, supplied):
        raise GuidanceError(f"{code} {json.dumps(name, ensure_ascii=False)} {message_for(code)}")
    return path, policy


def configure(draft, destination):
    """Validate against the final location before saving. Authorization never calls the upstream."""
    print(msg(
        "Verify what the upstream tool actually does before granting access. Names in the catalog do not establish "
        "permissions. Choose compute alone only for a tool that performs pure computation.",
        "请先核实上游的真实行为。工具名和参数名来自目录，不代表可信授权。只有纯计算工具才能单独选择 compute。"))
    workspace = input(msg(
        "workspace (relative to the policy file, press Enter for .): ",
        "workspace（相对策略文件，直接回车使用 .）：")) or "."
    if not workspace.strip() or workspace != workspace.strip():
        raise GuidanceError(msg("Enter a workspace without leading or trailing whitespace.", "workspace 不能带有首尾空白。"))
    tools = {}
    for name, spec in draft["tools"].items():
        print(msg("Tool", "工具"), json.dumps(name, ensure_ascii=False))
        print(msg("Parameters", "参数"), json.dumps(spec["parameters"], ensure_ascii=False),
              msg("Required", "必填"), json.dumps(spec["required"], ensure_ascii=False))
        answer = input(msg(
            "Capabilities: read/write/network/execute/compute (comma-separated, press Enter to skip): ",
            "能力 read/write/network/execute/compute（多项用逗号分隔，回车跳过）："))
        if not answer.strip():
            if spec.get("sensitive_text"):
                raise GuidanceError(msg(
                    "This tool was selected with --sensitive-text. To skip it, remove that option and start again.",
                    "不可跳过 --sensitive-text 指定的工具。请移除该选项后重新选择。"))
            continue
        choices = [item.strip() for item in answer.split(",")]
        caps = set(choices)
        if len(caps) != len(choices) or not caps <= CAPABILITIES:
            raise GuidanceError(msg(
                "Enter valid capability names once each, separated by commas.",
                "请输入不重复的能力名称，多个名称之间用逗号分隔。"))
        tools[name] = _authorize(spec, caps)
    if not tools:
        raise GuidanceError(msg("No tools were selected.", "未选择任何工具。"))
    data = dict(draft, tools=tools, workspace=workspace)
    initial = _validate(data, destination)
    print(msg(
        "Review these grants before saving. Tool calls can occur in any order. Only selected tools will be "
        "registered.",
        "即将保存以下授权，未设置调用顺序限制。未选工具不会登记。"))
    for name, spec in tools.items():
        print(json.dumps(name, ensure_ascii=False), ", ".join(spec["capabilities"]))
        if spec.get("sensitive_text"):
            print(msg(
                "sensitive_text is enabled. Each whole text block from this tool, including error text, will be "
                "tracked as a credential.",
                "  sensitive_text 已开启。此工具每个文本块的整值都会作为凭证追踪，包括错误文本。"))
    if input(msg("Type YES to save these grants. Any other input cancels: ", "确认保存请输入 YES，其他输入取消：")) != "YES":
        raise GuidanceError(msg("Authorization was not confirmed.", "未确认授权。"))
    # Recheck the final path and grants after the user confirms, as the filesystem may have changed.
    if initial != _validate(data, destination):
        raise GuidanceError(msg(
            "The destination path or authorization scope changed during confirmation. Review it again.",
            "确认期间目标路径或授权边界发生变化，请重新核对。"))
    return data
