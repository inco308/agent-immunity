"""离线收集明确授权。只处理已经过草稿转换的工具，所有选择均由用户给出。"""
import json

from .core.policy import CAPABILITIES, Policy, PolicyFieldError, resolved, strict_json
from .doctor import INPUT_ERRORS, MESSAGES, deployment_issues


class GuidanceError(ValueError):
    """可以直接显示的简短诊断，不拼接用户输入或底层异常。"""


def _fields(key, spec):
    if any("," in name or name != name.strip() for name in spec["parameters"]):
        raise GuidanceError("参数名含逗号或首尾空格，请改用非交互草稿手动配置。")
    names = [name.strip() for name in input(f"{key}（必填字符串参数名，多个用逗号分隔）：").split(",")]
    if (len(names) != len(set(names)) or
            any(name not in spec["required"] or spec["parameters"][name] != "string" for name in names)):
        raise GuidanceError(f"{key} 只能选择不重复的必填字符串参数。")
    return names


def _scope(prompt):
    value = input(prompt)
    if not value.strip() or value != value.strip():
        raise GuidanceError("目录或网络目标不能为空或带有首尾空白。")
    return value


def _authorize(spec, caps):
    result = dict(spec, capabilities=sorted(caps))
    if caps & {"read", "write"}:
        result["path_fields"] = _fields("path_fields", spec)
        result["roots"] = [_scope("允许访问的一个现有目录（相对 workspace）：")]
    if "network" in caps:
        result["url_fields"] = _fields("url_fields", spec)
        if set(result["url_fields"]).intersection(result.get("path_fields", [])):
            raise GuidanceError("同一参数不能同时用作文件路径和网络目标。")
        result["origins"] = [_scope("允许的一个 HTTP(S) 来源（协议、主机、可选端口）：")]
    if "execute" in caps:
        raw = input("允许执行的一组完整 JSON 参数（明文保存，请勿包含凭证）：")
        try:
            item = strict_json(raw)
        except INPUT_ERRORS as exc:
            raise GuidanceError("执行参数必须是键名唯一的 JSON 对象。") from exc
        if not isinstance(item, dict):
            raise GuidanceError("执行参数必须是完整的 JSON 对象。")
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
        raise GuidanceError("请检查工作区是否存在、执行参数是否合法，以及输出目录是否可访问。") from exc
    for code, name in deployment_issues(policy, path, supplied):
        raise GuidanceError(f"{code} {json.dumps(name, ensure_ascii=False)} {MESSAGES[code]}")
    return path, policy


def configure(draft, destination):
    """按最终策略文件所在目录校验；确认前不写文件、不调用上游。"""
    print("请先核实上游的真实行为。工具名和参数名来自目录，不代表可信授权。只有纯计算工具才能单独选择 compute。")
    workspace = input("workspace（相对策略文件，直接回车使用 .）：") or "."
    if not workspace.strip() or workspace != workspace.strip():
        raise GuidanceError("workspace 不能带有首尾空白。")
    tools = {}
    for name, spec in draft["tools"].items():
        print("工具", json.dumps(name, ensure_ascii=False))
        print("参数", json.dumps(spec["parameters"], ensure_ascii=False),
              "必填", json.dumps(spec["required"], ensure_ascii=False))
        answer = input("能力 read/write/network/execute/compute（多项用逗号分隔，回车跳过）：")
        if not answer.strip():
            if spec.get("sensitive_text"):
                raise GuidanceError("不可跳过 --sensitive-text 指定的工具。请移除该选项后重新选择。")
            continue
        choices = [item.strip() for item in answer.split(",")]
        caps = set(choices)
        if len(caps) != len(choices) or not caps <= CAPABILITIES:
            raise GuidanceError("请输入不重复的能力名称，多个名称之间用逗号分隔。")
        tools[name] = _authorize(spec, caps)
    if not tools:
        raise GuidanceError("未选择任何工具。")
    data = dict(draft, tools=tools, workspace=workspace)
    initial = _validate(data, destination)
    print("即将保存以下授权，未设置调用顺序限制。未选工具不会登记。")
    for name, spec in tools.items():
        print(json.dumps(name, ensure_ascii=False), ", ".join(spec["capabilities"]))
        if spec.get("sensitive_text"):
            print("  sensitive_text 已开启。此工具每个文本块的整值都会作为凭证追踪，包括错误文本。")
    if input("确认保存请输入 YES，其他输入取消：") != "YES":
        raise GuidanceError("未确认授权。")
    # 用户可能长时间停在确认提示，保存前重新解析最终目录和授权边界。
    if initial != _validate(data, destination):
        raise GuidanceError("确认期间目标路径或授权边界发生变化，请重新核对。")
    return data
