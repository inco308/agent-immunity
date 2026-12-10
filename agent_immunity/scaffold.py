"""从工具目录提取可核对的参数形状，生成尚未授权的策略草稿。"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from unicodedata import category

from .core.policy import MAX_POLICY_BYTES, PARAMETER_TYPES, POLICY_FORMAT_VERSION
from .doctor import ANNOTATIONS, INPUT_ERRORS, input_file_hint, read_catalog


def _safe_name(name):
    # 名称会写入草稿。拒绝控制符、方向控制、孤立代理码位和行分隔符。
    return (isinstance(name, str) and bool(name.strip())
            and all(category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in name))


def _draft_tool(schema, position):
    where = f"第 {position} 个工具"
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError(f"{where}的输入必须是对象类型")
    if schema.keys() - ANNOTATIONS - {"type", "properties", "required", "additionalProperties"}:
        raise ValueError(f"{where}含无法写入草稿的输入约束，请手动核对")
    if not isinstance(schema.get("additionalProperties", True), bool):
        raise ValueError(f"{where}的 additionalProperties 必须为布尔值")

    properties = schema.get("properties", {})
    if not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties):
        raise ValueError(f"{where}的 properties 必须是以字符串为键的对象")
    parameters = {}
    for index, name in enumerate(sorted(properties), 1):
        field = f"{where}的第 {index} 个字段"
        if not _safe_name(name):
            raise ValueError(f"{field}的名称为空或含不安全字符")
        spec = properties[name]
        if not isinstance(spec, dict) or spec.keys() - ANNOTATIONS - {"type"}:
            raise ValueError(f"{field}不是简单类型声明或含额外约束，请手动核对")
        kind = spec.get("type")
        if not isinstance(kind, str) or kind not in PARAMETER_TYPES:
            raise ValueError(f"{field}须声明单一且受支持的类型")
        parameters[name] = kind

    required = schema.get("required", [])
    if not isinstance(required, list):
        raise ValueError(f"{where}的 required 必须是数组")
    seen = set()
    for index, name in enumerate(required, 1):
        if not isinstance(name, str) or name not in parameters or name in seen:
            raise ValueError(f"{where}的第 {index} 个必填项无效、未声明或重复")
        seen.add(name)

    # 即使是无参数工具也必须由维护者补齐能力，不能从名称或描述推断。
    return {"capabilities": [], "output_untrusted": True,
            "parameters": parameters, "required": sorted(seen)}


def make_draft(catalog, tools=None) -> dict:
    """仅转换选中的工具。工具和字段的诊断序号从名称排序后的第一项开始。"""
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError("目录中没有可用工具")
    if tools is not None and (not isinstance(tools, list) or not tools):
        raise ValueError("请选择至少一个工具")
    selected = set()
    for index, name in enumerate(catalog if tools is None else tools, 1):
        if not isinstance(name, str) or name not in catalog:
            raise ValueError(f"第 {index} 项工具选择无效或不在目录中")
        if name in selected:
            raise ValueError(f"第 {index} 项工具选择重复")
        selected.add(name)

    drafts = {}
    for position, name in enumerate(sorted(selected), 1):
        if not _safe_name(name):
            raise ValueError(f"第 {position} 个工具的名称为空或含不安全字符")
        if name == "START":
            raise ValueError(f"第 {position} 个工具的默认状态名与保留状态冲突，请手动指定其他 state")
        drafts[name] = _draft_tool(catalog[name], position)
    return {"version": POLICY_FORMAT_VERSION, "workspace": ".", "tools": drafts}


def _write_new(path, data):
    """先完整写入同目录临时文件，再以不覆盖目标的方式发布。"""
    if os.name == "nt":
        reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
        if ":" in os.path.splitdrive(str(path))[1] or reserved:
            raise OSError("不支持设备或数据流")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".draft-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
        if os.name == "nt":
            # Windows 的 rename 在目标已存在时失败，POSIX 的 rename 会覆盖。
            temp.rename(path)
            temp = None
        else:
            os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="agent-immunity init", allow_abbrev=False,
        description="默认离线生成未授权的策略草稿。使用 --interactive 可逐项确认工具能力和边界。")
    parser.add_argument("--catalog", type=Path, required=True, help="完整 tools/list 快照（UTF-8 JSON）")
    parser.add_argument("--tool", action="append", help="精确工具名，可重复指定不同工具，省略时处理全部")
    parser.add_argument("--sensitive-text", action="append", default=[], metavar="TOOL",
                        help="仅为指定的已选工具追踪各文本块整值。可重复指定不同工具，不授予权限")
    parser.add_argument("--interactive", action="store_true", help="逐个选择能力与边界，明确确认后生成可加载策略")
    parser.add_argument("--output", type=Path, required=True, help="新建文件，父目录须存在，不覆盖已有文件")
    args = parser.parse_args(argv)
    try:
        catalog = read_catalog(args.catalog)
    except OSError as error:
        print(input_file_hint("--catalog", args.catalog, error), file=sys.stderr)
        return 1
    except INPUT_ERRORS:
        print("无法读取完整工具目录，请核对 UTF-8 JSON、工具名唯一性和分页状态。", file=sys.stderr)
        return 1
    try:
        draft = make_draft(catalog, args.tool)
        for index, name in enumerate(args.sensitive_text, 1):
            spec = draft["tools"].get(name)
            if spec is None or "sensitive_text" in spec:
                raise ValueError(f"第 {index} 项 --sensitive-text 须为已选工具且不能重复")
            spec["sensitive_text"] = True
    except ValueError as exc:
        print(f"未生成草稿。{exc}。可用 --tool 逐个选择简单工具，复杂约束请手动配置。", file=sys.stderr)
        return 1
    if args.interactive:
        from .guidance import GuidanceError, configure
        try:
            if sys.stdin is None:
                raise GuidanceError("需要可用的标准输入。")
            if args.output.exists() or args.output.is_symlink():
                raise GuidanceError("输出文件已存在，请指定新文件。")
            draft = configure(draft, args.output)
        except GuidanceError as exc:
            print(f"未保存策略。{exc}", file=sys.stderr)
            return 1
        except (KeyboardInterrupt, EOFError, OSError, UnicodeError):
            print("交互中止或输入不可用，未保存策略。重定向输入须使用 UTF-8。", file=sys.stderr)
            return 1
    try:
        data = (json.dumps(draft, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    except (ValueError, RecursionError):
        print("无法将输入编码为有效的 UTF-8 JSON。", file=sys.stderr)
        return 1
    if len(data) > MAX_POLICY_BYTES:
        print("输出超过策略的 1 MiB 大小限制，请用 --tool 缩小选择范围。", file=sys.stderr)
        return 1
    try:
        _write_new(args.output, data)
    except FileExistsError:
        print("输出文件已存在，未覆盖。请用 --output 指定新文件。", file=sys.stderr)
        return 1
    except OSError:
        print("无法创建文件，请检查输出目录和文件权限。", file=sys.stderr)
        return 1
    if args.interactive:
        print(f"已保存 {len(draft['tools'])} 个工具的策略。请在部署前核对上游实际行为。")
        return 0
    print(f"已生成 {len(draft['tools'])} 个工具的草稿，尚未授权。"
          "请核实上游行为，填写 capabilities 和对应限制，再运行 agent-immunity-check。")
    return 0
