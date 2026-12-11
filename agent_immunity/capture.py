"""Capture the tool catalog from a trusted stdio server for offline policy checks."""
from importlib.metadata import PackageNotFoundError, version
import json
import logging
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

from ._cli_language import CLIParser, cli_command, msg

PROTOCOL_VERSION = "2025-06-18"
MAX_PAGES = 32
MAX_TOOLS = 512
MAX_BYTES = 1024 * 1024

# Strip documentation annotations only from schema nodes; preserve property names, enum values and unknown constraints.
_ANNOTATIONS = {"$comment", "title", "description", "examples", "default", "readOnly", "writeOnly", "deprecated"}
_SCHEMA_MAPS = {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"}
_SCHEMA_LISTS = {"prefixItems", "allOf", "anyOf", "oneOf"}
_SCHEMAS = {
    "additionalProperties", "unevaluatedProperties", "propertyNames", "additionalItems",
    "unevaluatedItems", "contains", "not", "if", "then", "else", "contentSchema",
}


class CatalogError(ValueError):
    """A diagnostic that can be shown without exposing upstream data."""


def strip_annotations(schema):
    if not isinstance(schema, dict):
        return schema
    clean = {}
    for key, value in schema.items():
        if key in _ANNOTATIONS:
            continue
        if key in {"$ref", "$dynamicRef", "$recursiveRef"} and isinstance(value, str):
            # Reject references that may rely on an annotation being removed.
            # A business property with the same name also warrants checking the original schema.
            fragment = unquote(urlsplit(value).fragment)
            tokens = {s.replace("~1", "/").replace("~0", "~") for s in fragment.split("/")[1:]}
            if tokens & _ANNOTATIONS:
                raise CatalogError(msg("The input schema references a documentation annotation that cannot be removed safely.",
                                       "输入 schema 的引用可能依赖文档注解，无法安全精简"))
        if key in _SCHEMA_MAPS and isinstance(value, dict):
            clean[key] = {name: strip_annotations(child) for name, child in value.items()}
        elif (key in _SCHEMA_LISTS or key == "items") and isinstance(value, list):
            clean[key] = [strip_annotations(child) for child in value]
        elif key in _SCHEMAS or key == "items":
            clean[key] = strip_annotations(value)
        else:
            clean[key] = value
    return clean


def _entry(tool):
    if not isinstance(tool.name, str) or not tool.name or not isinstance(tool.inputSchema, dict):
        raise CatalogError(msg("An upstream tool is missing a valid name or input schema.", "上游返回的工具缺少有效名称或输入 schema"))
    item = {"name": tool.name, "inputSchema": strip_annotations(tool.inputSchema)}
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


async def collect_pages(list_page, deadline, max_pages=MAX_PAGES, max_tools=MAX_TOOLS, max_bytes=MAX_BYTES):
    """Return only complete catalogs, including framing and the newline in the byte limit."""
    prefix, suffix = b'{"tools":[', b']}\n'
    size = len(prefix) + len(suffix)
    entries, names, cursors = [], set(), set()
    cursor = None
    for _ in range(max_pages):
        page = await list_page(cursor)
        for tool in page.tools:
            if tool.name in names:
                raise CatalogError(msg("The upstream catalog lists a tool name more than once.", "上游分页目录含重复工具名"))
            if len(entries) >= max_tools:
                raise CatalogError(msg("The catalog exceeds the tool count limit.", "工具数量超过采集上限"))
            entry = _entry(tool)
            size += len(entry) + bool(entries)
            if size > max_bytes:
                raise CatalogError(msg("The catalog snapshot exceeds the byte limit.", "目录快照超过字节上限"))
            names.add(tool.name)
            entries.append(entry)
        if time.monotonic() >= deadline:
            raise CatalogError(msg("Catalog capture timed out.", "采集超时"))
        cursor = page.nextCursor
        if cursor is None:
            return prefix + b",".join(entries) + suffix
        if not isinstance(cursor, str) or cursor in cursors:
            raise CatalogError(msg("The upstream pagination cursor is invalid or repeated.", "上游游标无效或重复"))
        cursors.add(cursor)
    raise CatalogError(msg("The catalog exceeds the page limit.", "目录页数超过采集上限"))


async def _capture(command, cwd, timeout, errlog):
    import anyio
    from mcp import ClientSession, StdioServerParameters, types
    from mcp.client.stdio import stdio_client

    deadline = time.monotonic() + timeout
    parameters = StdioServerParameters(command=command[0], args=command[1:], cwd=cwd)
    async with stdio_client(parameters, errlog=errlog) as (read, write), ClientSession(read, write) as session:
        # Share the deadline across the handshake and every catalog page.
        with anyio.fail_after(max(0, deadline - time.monotonic())):
            # Use the typed API to request the proxy version instead of the SDK 1.30.0 default.
            request = types.InitializeRequest(params=types.InitializeRequestParams(
                protocolVersion=PROTOCOL_VERSION,
                capabilities=types.ClientCapabilities(),
                clientInfo=types.Implementation(name="agent-immunity-catalog", version="1"),
            ))
            result = await session.send_request(types.ClientRequest(request), types.InitializeResult)
            if result.protocolVersion != PROTOCOL_VERSION:
                raise CatalogError(msg("The upstream server did not negotiate the required MCP version 2025-06-18.",
                                       "上游没有协商到所需的 MCP 2025-06-18"))
            if result.capabilities.tools is None:
                raise CatalogError(msg("The upstream server did not advertise the tools capability.", "上游没有声明 tools 能力"))
            await session.send_notification(types.ClientNotification(types.InitializedNotification()))

            async def list_page(cursor):
                params = types.PaginatedRequestParams(cursor=cursor) if cursor is not None else None
                return await session.list_tools(params=params)

            return await collect_pages(list_page, deadline)


def write_atomic(output, data):
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".catalog-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, output)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _safe_reason(error):
    # Only relay known diagnostics. SDK exceptions can contain raw upstream data.
    if isinstance(error, CatalogError):
        return str(error)
    if isinstance(error, TimeoutError):
        return msg("Catalog capture timed out.", "采集超时")
    for inner in getattr(error, "exceptions", ()):
        reason = _safe_reason(inner)
        if reason:
            return reason
    return None


@cli_command
def main(argv=None):
    parser = CLIParser(description=msg(__doc__, "用官方 SDK 从受信 stdio 上游采集原始工具接口，供离线策略体检。"), epilog=msg(
        "Use --output snapshot.json [--timeout SECONDS] [--cwd DIR] -- PROGRAM [ARG ...]. "
        "Starting the server may have side effects. Store the snapshot securely because schemas can contain sensitive constants.",
        "用法：--output 快照.json [--timeout 秒] [--cwd 目录] -- 可执行程序 [参数...]。"
        "启动受信上游时，其自身可能执行初始化副作用。输入 schema 可包含敏感常量，请妥善保存快照。"
    ))
    parser.add_argument("--output", type=Path, required=True,
                        help=msg("Atomically replace this file after capture succeeds.", "采集成功后原子替换此文件"))
    parser.add_argument("--cwd", type=Path,
                        help=msg("Server working directory (default: current directory).", "受信上游的工作目录，默认为当前目录"))
    parser.add_argument("--timeout", type=float, default=30,
                        help=msg("Total seconds for the handshake and all catalog pages.", "握手和全部分页的总时限，单位秒"))
    separator = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:separator])
    command = argv[separator + 1:]
    if not command or not command[0]:
        parser.error(msg("Specify the trusted upstream command after --.", "请在 -- 后指定受信上游命令"))
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 300:
        parser.error(msg("--timeout must be greater than 0 and at most 300 seconds.", "时限必须大于 0 且不超过 300 秒"))
    try:
        if version("mcp") != "1.30.0":
            raise ImportError
        import anyio
    except (ImportError, PackageNotFoundError):
        print(msg("Catalog capture requires the official MCP SDK. Run python -m pip install 'mcp==1.30.0' "
                  "or, from the repository, python -m pip install --require-hashes -r interop/requirements.lock",
                  "采集需要官方 MCP SDK：请执行 python -m pip install 'mcp==1.30.0'，"
                  "或在仓库内执行 python -m pip install --require-hashes -r interop/requirements.lock"), file=sys.stderr)
        return 2

    previous_logging = logging.root.manager.disable
    try:
        # A malformed-input exception may contain the entire upstream frame.
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w", encoding="utf-8") as errlog:
            data = anyio.run(_capture, command, args.cwd, args.timeout, errlog)
        write_atomic(args.output, data)
    except Exception as exc:
        print(_safe_reason(exc) or msg("Catalog capture failed. Check the upstream protocol, launch environment and output path.",
                                       "目录采集失败，请检查上游协议、启动环境和输出位置"), file=sys.stderr)
        return 1
    finally:
        logging.disable(previous_logging)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
