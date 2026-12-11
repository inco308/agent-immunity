"""Load trusted local policy. Tool descriptions and model output cannot grant permissions."""
import json
import math
import ntpath
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from urllib.parse import urlsplit

from .._cli_language import msg

class PolicyError(ValueError):
    pass

POLICY_FORMAT_VERSION = 1
MAX_POLICY_BYTES = 1024 * 1024
UNSUPPORTED_VERSION_HINT = (
    f"当前网关支持策略格式 version={POLICY_FORMAT_VERSION}。请恢复最近通过验收的配套策略，"
    "或使用支持目标策略格式的网关，再运行策略体检。"
)

def version_hint():
    return msg(f"This gateway supports policy format version={POLICY_FORMAT_VERSION}. Restore the last verified "
               "matching policy or use a gateway that supports the requested format, then run the policy check.",
               UNSUPPORTED_VERSION_HINT)


class UnsupportedPolicyVersion(PolicyError):
    """The policy declares an integer format version this gateway cannot interpret."""

TOP_LEVEL_FIELDS = {"version", "workspace", "tools", "transitions", "max_bytes", "max_secrets", "max_events"}
TOOL_FIELDS = {"capabilities", "parameters", "required", "path_fields", "roots", "url_fields", "origins",
               "allowed_arguments", "output_untrusted", "sensitive_fields", "sensitive_text", "sensitive_text_roots", "state"}
PARAMETER_TYPES = {"string", "integer", "number", "boolean", "object", "array"}
CAPABILITIES = {"read", "write", "network", "execute", "compute"}

def name_phrase(value, limit=32):
    """Return a bounded, printable configuration name for use in diagnostics."""
    text = value if isinstance(value, str) else repr(value)
    text = "".join(char if char.isprintable() else "?" for char in text)
    return text if len(text) <= limit else text[:limit] + "…"

class PolicyFieldError(PolicyError):
    """Identify the tool and policy field without disclosing the field value."""

    def __init__(self, tool, field, message):
        self.tool = name_phrase(tool)
        self.field = field
        super().__init__(msg("Tool {}: {} {}", "工具 {} 的 {} {}").format(self.tool, field, message))

def key_phrase(keys, limit=3):
    """List a bounded number of field names and include the total when the list is longer."""
    names = sorted(name_phrase(key) for key in keys)
    if not names:
        return ""
    shown = msg(", ", "、").join(names[:limit])
    return shown + (msg(" ({} total)", " 等 {} 项").format(len(names)) if len(names) > limit else "")

def _windows_reserved(part):
    """Apply Windows device-name rules on every host, including Python versions before 3.13."""
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()

def resolved(path, strict=False):
    try:
        if strict:
            return path.resolve(strict=True)
        # An output file may not exist yet. Strictly resolve its nearest existing ancestor.
        # Non-strict Windows resolution can suppress errors such as link loops and permission failures.
        missing = []
        current = path
        while True:
            try:
                current.lstat()
            except FileNotFoundError:
                parent = current.parent
                if parent == current:
                    raise PolicyError(msg("The path has no resolvable root", "路径不存在可解析的根目录")) from None
                missing.append(current.name)
                current = parent
            else:
                existing = current.resolve(strict=True)
                if missing and not existing.is_dir():
                    raise PolicyError(msg("A missing path component must be below a directory", "不存在的路径组件必须位于目录之下"))
                return existing.joinpath(*reversed(missing))
    except RuntimeError as exc:
        # Python 3.10–3.12 reports symlink loops as RuntimeError.
        raise PolicyError(msg("The path could not be resolved safely", "路径无法安全解析")) from exc

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(msg("Duplicate JSON key", "重复的 JSON 键"))
            result[key] = value
        return result
    def constant(value):
        raise ValueError(msg("Non-finite numbers are not valid JSON", "JSON 不允许非有限数值"))
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)

def string_list(value, name):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value) or len(set(value)) != len(value):
        raise PolicyError(msg("{} must be a list of unique, nonempty strings", "{} 必须是无重复的非空字符串列表").format(name))
    return tuple(value)

def _tool_strings(tool, spec, field):
    try:
        return string_list(spec.get(field, []), field)
    except PolicyError:
        raise PolicyFieldError(tool, field, msg("must be a list of unique, nonempty strings", "请填写无重复的非空字符串列表")) from None

def origin(url):
    if not isinstance(url, str) or any(ord(c) < 33 for c in url) or "\\" in url:
        raise PolicyError(msg("Invalid URL", "无效的 URL"))
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError()
        host = parts.hostname.encode("idna").decode("ascii").lower()
        port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
        if port == 0:
            raise ValueError()
        return parts.scheme, host, port
    except (ValueError, UnicodeError) as exc:
        raise PolicyError(msg("Only http/https URLs without user information are supported", "仅支持无用户信息的 http/https URL")) from exc

def contained(path, root):
    try:
        return os.path.commonpath([str(path), str(root)]) == str(root)
    except ValueError:
        return False

def file_roots_expanded(candidate_roots, baseline_roots):
    # Match each resolved directory or one of its ancestors against the loaded baseline roots.
    baseline = {str(root) for root in baseline_roots}
    for root in candidate_roots:
        if str(root) not in baseline and not any(str(parent) in baseline for parent in root.parents):
            return True
    return False

def _sensitive_text_roots(name, spec, workspace, caps, roots):
    field = "sensitive_text_roots"
    if field not in spec:
        return ()
    entries = _tool_strings(name, spec, field)
    if not entries or "read" not in caps or spec.get("sensitive_text"):
        raise PolicyFieldError(name, field, msg(
                "requires nonempty directories and read capability; it cannot be combined with sensitive_text",
                "请为具有 read 能力的工具指定非空目录列表，不能同时开启 sensitive_text"))
    # Windows may silently resolve blank or trailing-dot components to another directory.
    for item in entries:
        path = Path(item)
        if (path.anchor and not path.is_absolute()) or not item.strip() or any(
                part.endswith((" ", ".")) for part in path.parts):
            raise PolicyFieldError(name, field, msg(
                    "use unambiguous absolute or relative paths without parent components or trailing spaces or periods",
                    "请使用明确的绝对或相对路径，避免空白、上级目录及尾部空格或句点"))
    try:
        directories = tuple(resolved(workspace / item, strict=True) for item in entries)
    except (OSError, RuntimeError, ValueError):
        raise PolicyFieldError(name, field, msg("contains a missing or unresolvable directory", "含不存在或无法解析的目录")) from None
    if any(not directory.is_dir() for directory in directories) or file_roots_expanded(directories, roots):
        raise PolicyFieldError(name, field, msg("must contain existing directories within the roots for this tool", "必须是本工具 roots 范围内的现有目录"))
    return directories

@dataclass(frozen=True)
class ToolPolicy:
    capabilities: frozenset[str]
    parameters: object
    required: tuple[str, ...]
    path_fields: tuple[str, ...]
    roots: tuple[Path, ...]
    url_fields: tuple[str, ...]
    origins: frozenset[tuple]
    allowed_arguments: frozenset[str]
    output_untrusted: bool
    sensitive_fields: tuple[str, ...]
    state: str
    sensitive_text: bool = False
    sensitive_text_roots: tuple[Path, ...] = ()

    def tracks_text(self, arguments):
        """Use the canonical paths saved at call start without resolving links again on completion."""
        if self.sensitive_text or not self.sensitive_text_roots:
            return self.sensitive_text
        return any(
            Path(arguments[key]).is_relative_to(root)
            for key in self.path_fields for root in self.sensitive_text_roots
        )

    def input_schema(self):
        return {"type": "object", "properties": {key: {"type": value} for key, value in self.parameters.items()}, "required": list(self.required), "additionalProperties": False}

@dataclass(frozen=True)
class Policy:
    workspace: Path
    tools: Mapping[str, ToolPolicy]
    transitions: Mapping[str, frozenset[str]]
    max_bytes: int = 262144
    max_secrets: int = 128
    max_events: int = 256

    @classmethod
    def load(cls, path):
        # Present filesystem, decoding and JSON failures to callers as PolicyError.
        try:
            path = resolved(Path(path))
            if path.stat().st_size > MAX_POLICY_BYTES:
                raise PolicyError(msg("Policy file is too large", "策略文件过大"))
            text = path.read_text(encoding="utf-8")
        except PolicyError:
            raise
        except UnicodeDecodeError:
            raise PolicyError(msg("Policy file must contain valid UTF-8 JSON", "策略文件不是合法的 UTF-8 JSON")) from None
        except ValueError:
            raise PolicyError(msg("Invalid policy file path; check for invalid characters", "策略文件路径无效，请检查路径中的非法字符")) from None
        except OSError as exc:
            raise PolicyError(msg("Cannot read policy file: {}", "策略文件无法读取: {}").format(name_phrase(Path(path).name))) from exc
        try:
            data = strict_json(text)
        except (ValueError, RecursionError) as exc:
            raise PolicyError(msg("Policy file must contain valid UTF-8 JSON", "策略文件不是合法的 UTF-8 JSON")) from exc
        return cls.from_dict(data, path.parent)

    @classmethod
    def from_dict(cls, data, base=None):
        if not isinstance(data, dict):
            raise PolicyError(msg("Policy must be a JSON object", "策略必须是 JSON 对象"))
        version = data.get("version")
        if type(version) is not int:
            raise PolicyError(msg("Policy version must be an integer", "策略 version 必须是整数"))
        # Interpret tools and permissions only after verifying the policy format version.
        if version != POLICY_FORMAT_VERSION:
            raise UnsupportedPolicyVersion(version_hint())
        unknown = set(data) - TOP_LEVEL_FIELDS
        if unknown:
            raise PolicyError(msg("Unsupported top-level fields: {}", "不支持的顶层字段: {}").format(key_phrase(unknown)))
        if not isinstance(data.get("workspace"), str) or not data["workspace"]:
            raise PolicyError(msg("workspace must be a nonempty string", "缺少 workspace 字段，必须是非空字符串"))
        try:
            workspace = resolved(Path(base or Path.cwd()) / data["workspace"], strict=True)
        except PolicyError as exc:
            raise PolicyError(msg("Cannot resolve workspace: {}", "workspace 无法解析: {}").format(exc)) from exc
        except (OSError, RuntimeError, ValueError):
            raise PolicyError(msg(
                    "Workspace directory is missing or inaccessible; specify an existing directory",
                    "workspace 目录不存在或无法访问，请指定有效的现有目录")) from None
        if not workspace.is_dir():
            raise PolicyError(msg("workspace must be an existing directory", "workspace 必须是现有目录"))
        raw_tools = data.get("tools")
        if not isinstance(raw_tools, dict):
            raise PolicyError(msg("tools must be an object", "tools 必须是对象"))
        tools = {}
        for name, spec in raw_tools.items():
            if not isinstance(name, str) or not name:
                raise PolicyError(msg("Tool name must be a nonempty string: {}", "工具名必须是非空字符串: {}").format(name_phrase(name)))
            if not isinstance(spec, dict):
                raise PolicyError(msg("Tool {} must have an object definition", "工具 {} 的定义必须是对象").format(name_phrase(name)))
            unknown = set(spec) - TOOL_FIELDS
            if unknown:
                raise PolicyError(msg("Tool {} has unsupported fields: {}", "工具 {} 含不支持的字段: {}").format(name_phrase(name), key_phrase(unknown)))
            declared = _tool_strings(name, spec, "capabilities")
            caps = frozenset(declared)
            if not caps:
                raise PolicyFieldError(name, "capabilities", msg(
                        "is empty. Check what the upstream tool does and declare all capabilities it needs",
                        "未声明任何能力。请核对上游实际行为并列出所需的全部能力"))
            for index, capability in enumerate(declared, 1):
                if capability not in CAPABILITIES:
                    raise PolicyFieldError(name, "capabilities",
                                           msg("entry {} is invalid. Available capabilities: {}", "第 {} 项无效，可用能力为 {}").format(index, ', '.join(sorted(CAPABILITIES))))
            params = spec.get("parameters", {})
            if not isinstance(params, dict):
                raise PolicyError(msg("Tool {} parameters must be an object", "工具 {} 的 parameters 必须是对象").format(name_phrase(name)))
            for key, kind in params.items():
                if not isinstance(key, str) or not key:
                    raise PolicyError(msg("Tool {} parameter names must be nonempty strings", "工具 {} 的参数名必须是非空字符串").format(name_phrase(name)))
                if not isinstance(kind, str) or kind not in PARAMETER_TYPES:
                    raise PolicyError(
                        msg(
                            "Tool {} parameter {} has an unsupported type. Available types: {}",
                            "工具 {} 的参数 {} 使用了不支持的类型；可用类型: {}").format(name_phrase(name), name_phrase(key), ', '.join(sorted(PARAMETER_TYPES))))
            required = string_list(spec.get("required", list(params)), "required")
            paths = _tool_strings(name, spec, "path_fields")
            urls = _tool_strings(name, spec, "url_fields")
            undeclared = set(required) - params.keys()
            if undeclared:
                raise PolicyError(msg("Tool {} required contains undeclared parameters: {}", "工具 {} 的 required 含未声明参数: {}").format(name_phrase(name), key_phrase(undeclared)))
            for field, keys in (("path_fields", paths), ("url_fields", urls)):
                for index, key in enumerate(keys, 1):
                    if key not in params:
                        raise PolicyFieldError(name, field, msg(
                                "entry {} must refer to a required string parameter declared in parameters",
                                "第 {} 项应引用 parameters 中已声明的必填字符串参数").format(index))
                    if key not in required:
                        raise PolicyFieldError(name, field, msg(
                                "parameter {} must be required; declare it in parameters and add it to required",
                                "中的 {} 必须是必填字段，请在 parameters 声明并加入 required").format(name_phrase(key)))
                    if params.get(key) != "string":
                        raise PolicyFieldError(name, field, msg(
                                "parameter {} must be declared as a string in parameters",
                                "中的 {} 必须在 parameters 中声明为 string 类型").format(name_phrase(key)))
            root_names = _tool_strings(name, spec, "roots")
            try:
                roots = tuple(resolved(workspace / item, strict=True) for item in root_names)
            except (OSError, RuntimeError, ValueError):
                raise PolicyFieldError(name, "roots", msg(
                        "contains a missing or unresolvable directory; specify an existing directory inside the workspace",
                        "含不存在或无法解析的目录，请指定 workspace 内的现有目录")) from None
            if any(not root.is_dir() or not contained(root, workspace) for root in roots):
                raise PolicyFieldError(name, "roots", msg(
                        "must contain existing directories inside the workspace; check directory and link targets",
                        "必须是 workspace 内的现有目录，请核对目录和链接目标"))
            if caps & {"read", "write"}:
                if not paths:
                    hint = msg(" and set roots to existing workspace directories", "，并在 roots 指定 workspace 内的现有目录") if not roots else ""
                    raise PolicyFieldError(name, "path_fields", msg("is empty. List the required path parameters for file access", "为空。请列出读写所用的必填路径参数") + hint)
                if not roots:
                    raise PolicyFieldError(name, "roots", msg(
                            "is empty. Specify an existing directory inside the workspace for permitted file access",
                            "为空。请指定 workspace 内允许访问的现有目录"))
            origins = []
            for item in _tool_strings(name, spec, "origins"):
                try:
                    parts = urlsplit(item)
                    if parts.path not in ("", "/") or parts.query or parts.fragment:
                        raise ValueError()
                    origins.append(origin(item))
                except ValueError:
                    raise PolicyFieldError(name, "origins", msg(
                            "is invalid. Use an http or https scheme, host and optional port without user info, path, query or fragment",
                            "无效，请仅填写 http 或 https 协议、主机和可选端口，不含用户信息、路径、查询或片段")) from None
            if "network" in caps:
                if not urls:
                    hint = msg(" and list permitted HTTP(S) origins in origins", "，并在 origins 列出允许的 http 或 https 网络目标") if not origins else ""
                    raise PolicyFieldError(name, "url_fields", msg("is empty. List the required URL parameters for network access", "为空。network 工具请列出必填 URL 参数") + hint)
                if not origins:
                    raise PolicyFieldError(name, "origins", msg(
                            "is empty. Specify permitted network origins with an http or https scheme, host and optional port",
                            "为空。network 工具请列出允许的网络目标，仅填写 http 或 https 协议、主机和可选端口"))
            allowed = spec.get("allowed_arguments", [])
            if not isinstance(allowed, list):
                raise PolicyFieldError(name, "allowed_arguments", msg("must be a list of complete argument objects", "请填写完整参数对象的列表"))
            entries = set()
            for index, item in enumerate(allowed):
                if not isinstance(item, dict):
                    raise PolicyFieldError(name, "allowed_arguments", msg("entry {} must be a complete argument object", "第 {} 项请填写完整参数对象").format(index + 1))
                try:
                    entries.add(canonical(item))
                except (TypeError, ValueError, RecursionError, OverflowError):
                    raise PolicyFieldError(name, "allowed_arguments",
                                           msg(
                            "entry {} must be an encodable JSON argument object with finite numbers",
                            "第 {} 项必须是可编码的有限 JSON 参数对象").format(index + 1)) from None
            if "execute" in caps and not allowed:
                raise PolicyFieldError(name, "allowed_arguments", msg(
                        "is empty. List the complete argument objects that the execute tool may use",
                        "为空。execute 工具请逐项列出允许执行的完整参数对象"))
            untrusted = spec.get("output_untrusted", True)
            if type(untrusted) is not bool:
                raise PolicyError(msg("Tool {} output_untrusted must be boolean", "工具 {} 的 output_untrusted 必须是布尔值").format(name_phrase(name)))
            sensitive_text = spec.get("sensitive_text", False)
            if type(sensitive_text) is not bool:
                raise PolicyFieldError(name, "sensitive_text", msg("must be boolean", "必须是布尔值"))
            state = spec.get("state", name)
            if not isinstance(state, str) or not state or state == "START":
                raise PolicyError(msg("Tool {} state must be a nonempty string other than START", "工具 {} 的 state 必须是非空字符串且不等于 START").format(name_phrase(name)))
            tools[name] = ToolPolicy(
                caps, MappingProxyType(dict(params)), required, paths, roots, urls,
                frozenset(origins), frozenset(entries), untrusted,
                string_list(spec.get("sensitive_fields", []), "sensitive_fields"), state,
                sensitive_text=sensitive_text,
                sensitive_text_roots=_sensitive_text_roots(name, spec, workspace, caps, roots),
            )
        transitions = data.get("transitions", {})
        states = {"START"} | {spec.state for spec in tools.values()}
        if not isinstance(transitions, dict):
            raise PolicyError(msg("transitions must be an object", "transitions 必须是对象"))
        undefined = {key for key in transitions if key not in states}
        if undefined:
            raise PolicyError(msg("The transition table contains undefined states: {}", "状态表含未定义的状态: {}").format(key_phrase(undefined)))
        transitions = {k: frozenset(string_list(v, "transitions")) for k, v in transitions.items()}
        for state, targets in transitions.items():
            missing = set(targets) - states
            if missing:
                raise PolicyError(msg("State {} has undefined transition targets: {}", "状态 {} 的转移目标未定义: {}").format(name_phrase(state), key_phrase(missing)))
        limits = {}
        for key, default, upper in [("max_bytes", 262144, 1048576), ("max_secrets", 128, 4096), ("max_events", 256, 4096)]:
            value = data.get(key, default)
            if type(value) is not int or not 1 <= value <= upper:
                raise PolicyError(msg("{} must be an integer from 1 to {}", "{} 必须是 1 到 {} 之间的整数").format(key, upper))
            limits[key] = value
        return cls(workspace, MappingProxyType(tools), MappingProxyType(transitions), **limits)

    def validate_arguments(self, spec, arguments):
        if not isinstance(arguments, dict) or set(arguments) - spec.parameters.keys() or not set(spec.required) <= arguments.keys():
            raise PolicyError("参数缺失或包含未授权字段")
        checks = {"string": lambda x: isinstance(x, str), "integer": lambda x: type(x) is int, "number": lambda x: type(x) in (int, float) and math.isfinite(x), "boolean": lambda x: type(x) is bool, "object": lambda x: isinstance(x, dict), "array": lambda x: isinstance(x, list)}
        for key, value in arguments.items():
            if not checks[spec.parameters[key]](value):
                raise PolicyError("参数类型错误")
        # Copy the checked arguments so the caller cannot mutate them after validation.
        encoded = canonical(arguments)
        if len(encoded.encode("utf-8")) > self.max_bytes:
            raise PolicyError("参数超过大小限制")
        if "execute" in spec.capabilities and encoded not in spec.allowed_arguments:
            raise PolicyError("执行参数不在精确白名单中")
        result = json.loads(encoded)
        for key in spec.path_fields:
            value = result[key]
            drive, tail = ntpath.splitdrive(value)
            if not value or any(ord(c) < 32 for c in value) or ":" in tail or value.startswith(("\\\\", "//")) or (drive and not tail.startswith(("/", "\\"))) or (os.name != "nt" and (drive or "\\" in value)):
                raise PolicyError("不支持的路径格式")
            components = value.replace("\\", "/").split("/")
            if any(_windows_reserved(part) or (part not in ("", ".") and part.endswith((" ", "."))) for part in components):
                raise PolicyError("不支持设备名称或带尾部空白、句点的路径")
            if ".." in components:
                raise PolicyError("禁止路径穿越")
            path = resolved(self.workspace / value)
            if not any(contained(path, root) for root in spec.roots):
                raise PolicyError("路径超出允许根目录")
            result[key] = str(path)
        for key in spec.url_fields:
            if origin(result[key]) not in spec.origins:
                raise PolicyError("网络目标未授权")
        return result
