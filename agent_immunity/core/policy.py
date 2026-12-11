"""受信本地策略；不接受工具描述或模型输出授予权限。"""
import json
import math
import ntpath
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from urllib.parse import urlsplit

class PolicyError(ValueError):
    pass

POLICY_FORMAT_VERSION = 1
MAX_POLICY_BYTES = 1024 * 1024
UNSUPPORTED_VERSION_HINT = (
    f"当前网关支持策略格式 version={POLICY_FORMAT_VERSION}。请恢复最近通过验收的配套策略，"
    "或使用支持目标策略格式的网关，再运行策略体检。"
)

class UnsupportedPolicyVersion(PolicyError):
    """策略声明了当前网关无法解释的整数版本。"""

TOP_LEVEL_FIELDS = {"version", "workspace", "tools", "transitions", "max_bytes", "max_secrets", "max_events"}
TOOL_FIELDS = {"capabilities", "parameters", "required", "path_fields", "roots", "url_fields", "origins",
               "allowed_arguments", "output_untrusted", "sensitive_fields", "sensitive_text", "sensitive_text_roots", "state"}
PARAMETER_TYPES = {"string", "integer", "number", "boolean", "object", "array"}
CAPABILITIES = {"read", "write", "network", "execute", "compute"}

def name_phrase(value, limit=32):
    """把配置里的名称安全地放进错误信息：只截断展示，不回显取值内容。"""
    text = value if isinstance(value, str) else repr(value)
    text = "".join(char if char.isprintable() else "?" for char in text)
    return text if len(text) <= limit else text[:limit] + "…"

class PolicyFieldError(PolicyError):
    """仅暴露清洗后的工具名和固定策略键，供检查器定位配置错误。"""

    def __init__(self, tool, field, message):
        self.tool = name_phrase(tool)
        self.field = field
        super().__init__(f"工具 {self.tool} 的 {field} {message}")

def key_phrase(keys, limit=3):
    """列出字段名；数量过多时给出总数而不是整份清单。"""
    names = sorted(name_phrase(key) for key in keys)
    if not names:
        return ""
    shown = "、".join(names[:limit])
    return shown + (f" 等 {len(names)} 项" if len(names) > limit else "")

def _windows_reserved(part):
    """在所有宿主上按 Windows 规则检查设备名，兼容 Python 3.13 以前的版本。"""
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()

def resolved(path, strict=False):
    try:
        if strict:
            return path.resolve(strict=True)
        # 输出文件可能尚不存在，但已存在的祖先必须能被完整解析。
        # Windows 的非严格解析会吞掉链接环、权限等错误，不能用于安全判定。
        missing = []
        current = path
        while True:
            try:
                current.lstat()
            except FileNotFoundError:
                parent = current.parent
                if parent == current:
                    raise PolicyError("路径不存在可解析的根目录") from None
                missing.append(current.name)
                current = parent
            else:
                existing = current.resolve(strict=True)
                if missing and not existing.is_dir():
                    raise PolicyError("不存在的路径组件必须位于目录之下")
                return existing.joinpath(*reversed(missing))
    except RuntimeError as exc:
        # Python 3.10–3.12 将符号链接环报告为 RuntimeError。
        raise PolicyError("路径无法安全解析") from exc

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("重复的 JSON 键")
            result[key] = value
        return result
    def constant(value):
        raise ValueError("JSON 不允许非有限数值")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)

def string_list(value, name):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value) or len(set(value)) != len(value):
        raise PolicyError(f"{name} 必须是无重复的非空字符串列表")
    return tuple(value)

def _tool_strings(tool, spec, field):
    try:
        return string_list(spec.get(field, []), field)
    except PolicyError:
        raise PolicyFieldError(tool, field, "请填写无重复的非空字符串列表") from None

def origin(url):
    if not isinstance(url, str) or any(ord(c) < 33 for c in url) or "\\" in url:
        raise PolicyError("无效的 URL")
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
        raise PolicyError("仅支持无用户信息的 http/https URL") from exc

def contained(path, root):
    try:
        return os.path.commonpath([str(path), str(root)]) == str(root)
    except ValueError:
        return False

def file_roots_expanded(candidate_roots, baseline_roots):
    # 两边均已由策略加载器解析。匹配目录自身和完整祖先，避免逐对比较两份根列表。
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
        raise PolicyFieldError(name, field, "请为具有 read 能力的工具指定非空目录列表，不能同时开启 sensitive_text")
    # Windows 可能把纯空格或末尾的句点静默解析到另一个目录。
    for item in entries:
        path = Path(item)
        if (path.anchor and not path.is_absolute()) or not item.strip() or any(
                part.endswith((" ", ".")) for part in path.parts):
            raise PolicyFieldError(name, field, "请使用明确的绝对或相对路径，避免空白、上级目录及尾部空格或句点")
    try:
        directories = tuple(resolved(workspace / item, strict=True) for item in entries)
    except (OSError, RuntimeError, ValueError):
        raise PolicyFieldError(name, field, "含不存在或无法解析的目录") from None
    if any(not directory.is_dir() for directory in directories) or file_roots_expanded(directories, roots):
        raise PolicyFieldError(name, field, "必须是本工具 roots 范围内的现有目录")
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
        """只使用调用开始时保存的规范路径，避免在结果返回时重新解析链接。"""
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
        # 调用方只应处理 PolicyError：文件不存在、不可读、JSON 非法都在这里转换。
        try:
            path = resolved(Path(path))
            if path.stat().st_size > MAX_POLICY_BYTES:
                raise PolicyError("策略文件过大")
            text = path.read_text(encoding="utf-8")
        except PolicyError:
            raise
        except UnicodeDecodeError:
            raise PolicyError("策略文件不是合法的 UTF-8 JSON") from None
        except ValueError:
            raise PolicyError("策略文件路径无效，请检查路径中的非法字符") from None
        except OSError as exc:
            raise PolicyError(f"策略文件无法读取: {name_phrase(Path(path).name)}") from exc
        try:
            data = strict_json(text)
        except (ValueError, RecursionError) as exc:
            raise PolicyError("策略文件不是合法的 UTF-8 JSON") from exc
        return cls.from_dict(data, path.parent)

    @classmethod
    def from_dict(cls, data, base=None):
        if not isinstance(data, dict):
            raise PolicyError("策略必须是 JSON 对象")
        version = data.get("version")
        if type(version) is not int:
            raise PolicyError("策略 version 必须是整数")
        # 未知格式可能包含新字段。先判定版本，再解释该格式的工具与权限。
        if version != POLICY_FORMAT_VERSION:
            raise UnsupportedPolicyVersion(UNSUPPORTED_VERSION_HINT)
        unknown = set(data) - TOP_LEVEL_FIELDS
        if unknown:
            raise PolicyError(f"不支持的顶层字段: {key_phrase(unknown)}")
        if not isinstance(data.get("workspace"), str) or not data["workspace"]:
            raise PolicyError("缺少 workspace 字段，必须是非空字符串")
        try:
            workspace = resolved(Path(base or Path.cwd()) / data["workspace"], strict=True)
        except PolicyError as exc:
            raise PolicyError(f"workspace 无法解析: {exc}") from exc
        except (OSError, RuntimeError, ValueError):
            raise PolicyError("workspace 目录不存在或无法访问，请指定有效的现有目录") from None
        if not workspace.is_dir():
            raise PolicyError("workspace 必须是现有目录")
        raw_tools = data.get("tools")
        if not isinstance(raw_tools, dict):
            raise PolicyError("tools 必须是对象")
        tools = {}
        for name, spec in raw_tools.items():
            if not isinstance(name, str) or not name:
                raise PolicyError(f"工具名必须是非空字符串: {name_phrase(name)}")
            if not isinstance(spec, dict):
                raise PolicyError(f"工具 {name_phrase(name)} 的定义必须是对象")
            unknown = set(spec) - TOOL_FIELDS
            if unknown:
                raise PolicyError(f"工具 {name_phrase(name)} 含不支持的字段: {key_phrase(unknown)}")
            declared = _tool_strings(name, spec, "capabilities")
            caps = frozenset(declared)
            if not caps:
                raise PolicyFieldError(name, "capabilities", "未声明任何能力。请核对上游实际行为并列出所需的全部能力")
            for index, capability in enumerate(declared, 1):
                if capability not in CAPABILITIES:
                    raise PolicyFieldError(name, "capabilities",
                                           f"第 {index} 项无效，可用能力为 {', '.join(sorted(CAPABILITIES))}")
            params = spec.get("parameters", {})
            if not isinstance(params, dict):
                raise PolicyError(f"工具 {name_phrase(name)} 的 parameters 必须是对象")
            for key, kind in params.items():
                if not isinstance(key, str) or not key:
                    raise PolicyError(f"工具 {name_phrase(name)} 的参数名必须是非空字符串")
                if not isinstance(kind, str) or kind not in PARAMETER_TYPES:
                    raise PolicyError(
                        f"工具 {name_phrase(name)} 的参数 {name_phrase(key)} 使用了不支持的类型；"
                        f"可用类型: {', '.join(sorted(PARAMETER_TYPES))}")
            required = string_list(spec.get("required", list(params)), "required")
            paths = _tool_strings(name, spec, "path_fields")
            urls = _tool_strings(name, spec, "url_fields")
            undeclared = set(required) - params.keys()
            if undeclared:
                raise PolicyError(f"工具 {name_phrase(name)} 的 required 含未声明参数: {key_phrase(undeclared)}")
            for field, keys in (("path_fields", paths), ("url_fields", urls)):
                for index, key in enumerate(keys, 1):
                    if key not in params:
                        raise PolicyFieldError(name, field, f"第 {index} 项应引用 parameters 中已声明的必填字符串参数")
                    if key not in required:
                        raise PolicyFieldError(name, field, f"中的 {name_phrase(key)} 必须是必填字段，请在 parameters 声明并加入 required")
                    if params.get(key) != "string":
                        raise PolicyFieldError(name, field, f"中的 {name_phrase(key)} 必须在 parameters 中声明为 string 类型")
            root_names = _tool_strings(name, spec, "roots")
            try:
                roots = tuple(resolved(workspace / item, strict=True) for item in root_names)
            except (OSError, RuntimeError, ValueError):
                raise PolicyFieldError(name, "roots", "含不存在或无法解析的目录，请指定 workspace 内的现有目录") from None
            if any(not root.is_dir() or not contained(root, workspace) for root in roots):
                raise PolicyFieldError(name, "roots", "必须是 workspace 内的现有目录，请核对目录和链接目标")
            if caps & {"read", "write"}:
                if not paths:
                    hint = "，并在 roots 指定 workspace 内的现有目录" if not roots else ""
                    raise PolicyFieldError(name, "path_fields", "为空。请列出读写所用的必填路径参数" + hint)
                if not roots:
                    raise PolicyFieldError(name, "roots", "为空。请指定 workspace 内允许访问的现有目录")
            origins = []
            for item in _tool_strings(name, spec, "origins"):
                try:
                    parts = urlsplit(item)
                    if parts.path not in ("", "/") or parts.query or parts.fragment:
                        raise ValueError()
                    origins.append(origin(item))
                except ValueError:
                    raise PolicyFieldError(name, "origins", "无效，请仅填写 http 或 https 协议、主机和可选端口，不含用户信息、路径、查询或片段") from None
            if "network" in caps:
                if not urls:
                    hint = "，并在 origins 列出允许的 http 或 https 网络目标" if not origins else ""
                    raise PolicyFieldError(name, "url_fields", "为空。network 工具请列出必填 URL 参数" + hint)
                if not origins:
                    raise PolicyFieldError(name, "origins", "为空。network 工具请列出允许的网络目标，仅填写 http 或 https 协议、主机和可选端口")
            allowed = spec.get("allowed_arguments", [])
            if not isinstance(allowed, list):
                raise PolicyFieldError(name, "allowed_arguments", "请填写完整参数对象的列表")
            entries = set()
            for index, item in enumerate(allowed):
                if not isinstance(item, dict):
                    raise PolicyFieldError(name, "allowed_arguments", f"第 {index + 1} 项请填写完整参数对象")
                try:
                    entries.add(canonical(item))
                except (TypeError, ValueError, RecursionError, OverflowError):
                    raise PolicyFieldError(name, "allowed_arguments",
                                           f"第 {index + 1} 项必须是可编码的有限 JSON 参数对象") from None
            if "execute" in caps and not allowed:
                raise PolicyFieldError(name, "allowed_arguments", "为空。execute 工具请逐项列出允许执行的完整参数对象")
            untrusted = spec.get("output_untrusted", True)
            if type(untrusted) is not bool:
                raise PolicyError(f"工具 {name_phrase(name)} 的 output_untrusted 必须是布尔值")
            sensitive_text = spec.get("sensitive_text", False)
            if type(sensitive_text) is not bool:
                raise PolicyFieldError(name, "sensitive_text", "必须是布尔值")
            state = spec.get("state", name)
            if not isinstance(state, str) or not state or state == "START":
                raise PolicyError(f"工具 {name_phrase(name)} 的 state 必须是非空字符串且不等于 START")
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
            raise PolicyError("transitions 必须是对象")
        undefined = {key for key in transitions if key not in states}
        if undefined:
            raise PolicyError(f"状态表含未定义的状态: {key_phrase(undefined)}")
        transitions = {k: frozenset(string_list(v, "transitions")) for k, v in transitions.items()}
        for state, targets in transitions.items():
            missing = set(targets) - states
            if missing:
                raise PolicyError(f"状态 {name_phrase(state)} 的转移目标未定义: {key_phrase(missing)}")
        limits = {}
        for key, default, upper in [("max_bytes", 262144, 1048576), ("max_secrets", 128, 4096), ("max_events", 256, 4096)]:
            value = data.get(key, default)
            if type(value) is not int or not 1 <= value <= upper:
                raise PolicyError(f"{key} 必须是 1 到 {upper} 之间的整数")
            limits[key] = value
        return cls(workspace, MappingProxyType(tools), MappingProxyType(transitions), **limits)

    def validate_arguments(self, spec, arguments):
        if not isinstance(arguments, dict) or set(arguments) - spec.parameters.keys() or not set(spec.required) <= arguments.keys():
            raise PolicyError("参数缺失或包含未授权字段")
        checks = {"string": lambda x: isinstance(x, str), "integer": lambda x: type(x) is int, "number": lambda x: type(x) in (int, float) and math.isfinite(x), "boolean": lambda x: type(x) is bool, "object": lambda x: isinstance(x, dict), "array": lambda x: isinstance(x, list)}
        for key, value in arguments.items():
            if not checks[spec.parameters[key]](value):
                raise PolicyError("参数类型错误")
        # 深拷贝与限制一并进行，防止调用方在检查后修改原参数。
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
