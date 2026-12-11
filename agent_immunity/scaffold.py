"""Build an unapproved policy draft from supported input schemas in a tool catalog."""
import json
import os
import sys
import tempfile
from pathlib import Path
from unicodedata import category

from ._cli_language import CLIParser, cli_command, msg
from .core.policy import MAX_POLICY_BYTES, PARAMETER_TYPES, POLICY_FORMAT_VERSION
from .doctor import ANNOTATIONS, INPUT_ERRORS, input_file_hint, read_catalog


def _safe_name(name):
    # Draft names must exclude control characters, direction overrides, surrogates and line separators.
    return (isinstance(name, str) and bool(name.strip())
            and all(category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in name))


def _draft_tool(schema, position):
    where = msg("Tool {position}", "第 {position} 个工具").format(position=position)
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError(msg("{where} must have an object input schema", "{where}的输入必须是对象类型").format(where=where))
    if schema.keys() - ANNOTATIONS - {"type", "properties", "required", "additionalProperties"}:
        raise ValueError(msg(
            "{where} has input constraints the draft cannot express. Review them manually",
            "{where}含无法写入草稿的输入约束，请手动核对").format(where=where))
    if not isinstance(schema.get("additionalProperties", True), bool):
        raise ValueError(msg(
            "{where} must declare additionalProperties as a boolean",
            "{where}的 additionalProperties 必须为布尔值").format(where=where))

    properties = schema.get("properties", {})
    if not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties):
        raise ValueError(msg(
            "{where} must declare properties as an object with string keys",
            "{where}的 properties 必须是以字符串为键的对象").format(where=where))
    parameters = {}
    for index, name in enumerate(sorted(properties), 1):
        field = msg("{where}, field {index}", "{where}的第 {index} 个字段").format(where=where, index=index)
        if not _safe_name(name):
            raise ValueError(msg(
                "{field} has an empty name or unsafe characters",
                "{field}的名称为空或含不安全字符").format(field=field))
        spec = properties[name]
        if not isinstance(spec, dict) or spec.keys() - ANNOTATIONS - {"type"}:
            raise ValueError(msg(
                "{field} has a complex type or additional constraints. Review it manually",
                "{field}不是简单类型声明或含额外约束，请手动核对").format(field=field))
        kind = spec.get("type")
        if not isinstance(kind, str) or kind not in PARAMETER_TYPES:
            raise ValueError(msg(
                "{field} must declare a single supported type",
                "{field}须声明单一且受支持的类型").format(field=field))
        parameters[name] = kind

    required = schema.get("required", [])
    if not isinstance(required, list):
        raise ValueError(msg(
            "{where} must declare required as an array",
            "{where}的 required 必须是数组").format(where=where))
    seen = set()
    for index, name in enumerate(required, 1):
        if not isinstance(name, str) or name not in parameters or name in seen:
            raise ValueError(msg(
                "{where} has an invalid, undeclared or duplicate required field at position {index}",
                "{where}的第 {index} 个必填项无效、未声明或重复").format(where=where, index=index))
        seen.add(name)

    # Even tools without parameters require an explicit capability grant.
    return {"capabilities": [], "output_untrusted": True,
            "parameters": parameters, "required": sorted(seen)}


def make_draft(catalog, tools=None) -> dict:
    """Convert selected tools and report positions in sorted name order."""
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError(msg("The catalog contains no available tools", "目录中没有可用工具"))
    if tools is not None and (not isinstance(tools, list) or not tools):
        raise ValueError(msg("Select at least one tool", "请选择至少一个工具"))
    selected = set()
    for index, name in enumerate(catalog if tools is None else tools, 1):
        if not isinstance(name, str) or name not in catalog:
            raise ValueError(msg(
                "Tool selection {index} is invalid or absent from the catalog",
                "第 {index} 项工具选择无效或不在目录中").format(index=index))
        if name in selected:
            raise ValueError(msg("Tool selection {index} is duplicated", "第 {index} 项工具选择重复").format(index=index))
        selected.add(name)

    drafts = {}
    for position, name in enumerate(sorted(selected), 1):
        if not _safe_name(name):
            raise ValueError(msg(
                "Tool {position} has an empty name or unsafe characters",
                "第 {position} 个工具的名称为空或含不安全字符").format(position=position))
        if name == "START":
            raise ValueError(msg(
                "Tool {position} has a reserved default state name. Set a different state manually",
                "第 {position} 个工具的默认状态名与保留状态冲突，请手动指定其他 state").format(position=position))
        drafts[name] = _draft_tool(catalog[name], position)
    return {"version": POLICY_FORMAT_VERSION, "workspace": ".", "tools": drafts}


def _write_new(path, data):
    """Write the complete draft to a sibling temporary file, then publish without replacing an existing file."""
    if os.name == "nt":
        reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
        if ":" in os.path.splitdrive(str(path))[1] or reserved:
            raise OSError(msg("Device names and alternate data streams are unsupported", "不支持设备或数据流"))
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".draft-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
        if os.name == "nt":
            # Windows rename fails if the destination exists. POSIX rename would overwrite it.
            temp.rename(path)
            temp = None
        else:
            os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@cli_command
def main(argv=None):
    parser = CLIParser(
        prog="agent-immunity init", allow_abbrev=False,
        description=msg(
            "Generate an unapproved policy draft offline. Use --interactive to grant capabilities and set limits "
            "for each tool.",
            "默认离线生成未授权的策略草稿。使用 --interactive 可逐项确认工具能力和边界。"))
    parser.add_argument("--catalog", type=Path, required=True, help=msg(
        "Complete tools/list snapshot in UTF-8 JSON",
        "完整 tools/list 快照（UTF-8 JSON）"))
    parser.add_argument("--tool", action="append", help=msg(
        "Exact tool name. Repeat for different tools, or omit to select all.",
        "精确工具名，可重复指定不同工具，省略时处理全部"))
    parser.add_argument("--sensitive-text", action="append", default=[], metavar="TOOL",
                        help=msg(
                            "Track whole text blocks from this selected tool. Repeat for different tools. This "
                            "option grants no permissions.",
                            "仅为指定的已选工具追踪各文本块整值。可重复指定不同工具，不授予权限"))
    parser.add_argument("--interactive", action="store_true", help=msg(
        "Choose each tool's capabilities and limits, then confirm before saving a loadable policy.",
        "逐个选择能力与边界，明确确认后生成可加载策略"))
    parser.add_argument("--output", type=Path, required=True, help=msg(
        "New file in an existing directory. An existing file will not be overwritten.",
        "新建文件，父目录须存在，不覆盖已有文件"))
    args = parser.parse_args(argv)
    try:
        catalog = read_catalog(args.catalog)
    except OSError as error:
        print(input_file_hint("--catalog", args.catalog, error), file=sys.stderr)
        return 1
    except INPUT_ERRORS:
        print(msg(
            "Could not read a complete catalog. Check UTF-8 JSON, unique tool names and pagination.",
            "无法读取完整工具目录，请核对 UTF-8 JSON、工具名唯一性和分页状态。"), file=sys.stderr)
        return 1
    try:
        draft = make_draft(catalog, args.tool)
        for index, name in enumerate(args.sensitive_text, 1):
            spec = draft["tools"].get(name)
            if spec is None or "sensitive_text" in spec:
                raise ValueError(msg(
                    "--sensitive-text item {index} must name a selected tool exactly once",
                    "第 {index} 项 --sensitive-text 须为已选工具且不能重复").format(index=index))
            spec["sensitive_text"] = True
    except ValueError as exc:
        print(msg(
            "Draft not generated. {exc}. Use --tool to select simpler tools and configure complex constraints "
            "manually.",
            "未生成草稿。{exc}。可用 --tool 逐个选择简单工具，复杂约束请手动配置。").format(exc=exc), file=sys.stderr)
        return 1
    if args.interactive:
        from .guidance import GuidanceError, configure
        try:
            if sys.stdin is None:
                raise GuidanceError(msg("Interactive authorization requires standard input.", "需要可用的标准输入。"))
            if args.output.exists() or args.output.is_symlink():
                raise GuidanceError(msg("The output file already exists. Choose a new file.", "输出文件已存在，请指定新文件。"))
            draft = configure(draft, args.output)
        except GuidanceError as exc:
            print(msg("Policy not saved. {exc}", "未保存策略。{exc}").format(exc=exc), file=sys.stderr)
            return 1
        except (KeyboardInterrupt, EOFError, OSError, UnicodeError):
            print(msg(
                "The prompt was interrupted or the input could not be read. No policy was saved. Redirect input as "
                "UTF-8.",
                "交互中止或输入不可用，未保存策略。重定向输入须使用 UTF-8。"), file=sys.stderr)
            return 1
    try:
        data = (json.dumps(draft, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    except (ValueError, RecursionError):
        print(msg("Could not encode the input as valid UTF-8 JSON.", "无法将输入编码为有效的 UTF-8 JSON。"), file=sys.stderr)
        return 1
    if len(data) > MAX_POLICY_BYTES:
        print(msg(
            "The output exceeds the 1 MiB policy limit. Select fewer tools with --tool.",
            "输出超过策略的 1 MiB 大小限制，请用 --tool 缩小选择范围。"), file=sys.stderr)
        return 1
    try:
        _write_new(args.output, data)
    except FileExistsError:
        print(msg(
            "The output file already exists. Choose a new file with --output.",
            "输出文件已存在，未覆盖。请用 --output 指定新文件。"), file=sys.stderr)
        return 1
    except OSError:
        print(msg(
            "Could not create the file. Check the output directory and its permissions.",
            "无法创建文件，请检查输出目录和文件权限。"), file=sys.stderr)
        return 1
    if args.interactive:
        print(msg("Saved policy for {count} tool(s). Verify the upstream behavior before deployment.",
                  "已保存 {count} 个工具的策略。请在部署前核对上游实际行为。").format(count=len(draft["tools"])))
        return 0
    print(msg("Generated an unapproved draft for {count} tool(s). Verify the upstream behavior, "
              "set capabilities and limits, then run agent-immunity-check.",
              "已生成 {count} 个工具的草稿，尚未授权。请核实上游行为，填写 capabilities 和对应限制，"
              "再运行 agent-immunity-check。").format(count=len(draft["tools"])))
    return 0
