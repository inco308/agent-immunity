"""对受信上游执行固定调用并记录返回，用于升级前后的业务验收。

目录比较只看输入描述，看不出输出变化。本工具把同一组调用分别在升级前后各跑
一次，记下原始返回文本、结构化返回和展开后的字段路径，供
`scripts/upgrade_drill.py` 比较。

用法：

    agent-immunity-probe --calls calls.json --output before.json -- <升级前上游命令>

加上 --policy 时调用会经过代理，记录每次调用的判定码（放行记为 PASS），
用于核对"该被拒的确实被拒了"；再加上 --watch DIR 会在会话前后各拍一次
文件快照，记录新增、修改与删除，用于副作用验收。加上 --record-evidence
会在调用前采集同一会话的可见工具目录，记录目录与生效策略摘要、握手自报
版本等信息。直连模式不提供代理判定证据。

    agent-immunity-probe --calls calls.json --policy policy.json \
        --watch workspace --output obs.json -- <上游命令>

`calls.json` 形如：

    {"version": 1, "calls": [
      {"id": "convert-tokyo", "tool": "convert_time",
       "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "Asia/Tokyo"}}]}

观测文件可能包含上游返回的真实数据，请按敏感材料保存。
"""
import argparse
import hashlib
import json
import logging
import math
import os
import stat
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import sys
import time

from . import Policy, __version__
from ._cli_encoding import configure_cli_output
from .capture import _safe_reason, collect_pages, write_atomic
from .core.policy import canonical, strict_json
from .evidence import catalog_digest, policy_digest

MAX_CALLS = 64
MAX_TEXT = 262144
MAX_WATCH_FILES = 2000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
PROXY_MODULE = "agent_immunity.mcp_stdio"


class ProbeError(ValueError):
    pass


def load_calls(path):
    """读取调用清单；字段固定，避免把任意配置带进上游。"""
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
        # 解析器允许溢出浮点数与孤立代理字符，必须先确认可按协议发送。
        canonical(data).encode("utf-8")
    except (OSError, ValueError, RecursionError) as exc:
        raise ProbeError(f"调用清单无法读取: {Path(path).name}") from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ProbeError("调用清单必须是 version=1 的对象")
    calls = data.get("calls")
    if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_CALLS:
        raise ProbeError(f"calls 必须是 1 到 {MAX_CALLS} 项的列表")
    seen = set()
    for index, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ProbeError(f"第 {index + 1} 项必须是对象")
        unknown = set(call) - {"id", "tool", "arguments"}
        if unknown:
            raise ProbeError(f"第 {index + 1} 项含不支持的字段: {', '.join(sorted(unknown))}")
        name, tool = call.get("id"), call.get("tool")
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ProbeError(f"第 {index + 1} 项的 id 必须是非空且唯一的字符串")
        if not isinstance(tool, str) or not tool.strip():
            raise ProbeError(f"调用 {name} 的 tool 必须是非空字符串")
        arguments = call.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ProbeError(f"调用 {name} 的 arguments 必须是对象")
        seen.add(name)
    return calls


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _identity(info):
    # Windows 上同一文件的 lstat 与 fstat 可能采用不同的 ctime 语义。
    change_time = None if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change_time


def _open_file(path, flags):
    # 平台支持时，避免路径在检查后变成链接或会阻塞读取的管道。
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _digest(path, info):
    digest = hashlib.sha256()
    remaining = info.st_size
    with open(path, "rb", buffering=0, opener=_open_file) as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or _identity(info) != _identity(opened):
            return None
        while remaining:
            block = stream.read(min(65536, remaining))
            if not block:
                return None
            remaining -= len(block)
            digest.update(block)
        if _identity(info) != _identity(os.fstat(stream.fileno())):
            return None
    current = path.lstat()
    if _is_link(current) or _identity(info) != _identity(current):
        return None
    return digest.digest()


def snapshot(root, max_files=MAX_WATCH_FILES, *, content=False):
    """限制每个根目录的遍历与读取量。摘要仅供内存中的两次快照比较。"""
    base = Path(root)
    try:
        root_info = base.lstat()
    except OSError as exc:
        raise ProbeError(f"监控目录不存在或无法访问: {base.name}") from exc
    if _is_link(root_info) or not stat.S_ISDIR(root_info.st_mode):
        raise ProbeError(f"监控根必须是非链接目录: {base.name}")
    files = {}
    mode = "sha256" if content else "metadata"

    def incomplete(reason):
        return {"files": files, "mode": mode, "truncated": True, "reason": reason}

    remaining = MAX_SNAPSHOT_BYTES
    pending = [(base, root_info)]
    count = 0
    try:
        while pending:
            directory, expected = pending.pop()
            current = directory.lstat()
            if _is_link(current) or _identity(current) != _identity(expected):
                return incomplete("changed_during_scan")
            with os.scandir(directory) as entries:
                for entry in entries:
                    count += 1
                    if count > max_files:
                        return incomplete("entry_limit")
                    path = Path(entry.path)
                    info = path.lstat()
                    if _is_link(info):
                        return incomplete("link")
                    if stat.S_ISDIR(info.st_mode):
                        pending.append((path, info))
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        return incomplete("special_file")
                    record = [info.st_size, info.st_mtime_ns]
                    if content:
                        if info.st_size > min(MAX_FILE_BYTES, remaining):
                            return incomplete("byte_limit")
                        digest = _digest(path, info)
                        if digest is None:
                            return incomplete("changed_during_scan")
                        remaining -= info.st_size
                        record.append(digest)
                    files[str(path.relative_to(base))] = record
            if _identity(directory.lstat()) != _identity(expected):
                return incomplete("changed_during_scan")
    except OSError:
        return incomplete("io_error")
    return {"files": files, "mode": mode, "truncated": False}


def effects(before, after):
    """比较两次快照，给出新增、修改与删除的相对路径。"""
    old, new = before["files"], after["files"]
    mode = before.get("mode", "metadata")
    if mode != after.get("mode", "metadata"):
        raise ProbeError("同一目录的两次快照必须使用相同的比较方式")
    if before["truncated"] or after["truncated"]:
        # 不把未扫描到的路径误报为新增或删除。
        old, new = {}, {}
    reasons = {key: item["reason"] for key, item in (("before", before), ("after", after))
               if "reason" in item}
    return {
        "mode": mode,
        **({"incomplete": reasons} if reasons else {}),
        "created": sorted(set(new) - set(old)),
        "removed": sorted(set(old) - set(new)),
        "modified": sorted(path for path in set(old) & set(new) if old[path] != new[path]),
        "truncated": bool(before["truncated"] or after["truncated"]),
    }


def decision_of(meta):
    """从代理返回的 _meta 取判定码；没有标记说明调用被放行并转发给上游。"""
    if not isinstance(meta, dict):
        return "PASS"
    marker = meta.get("agent_immunity")
    if isinstance(marker, dict) and isinstance(marker.get("code"), str):
        return marker["code"]
    return "PASS"


def summarize(is_error, texts, structured):
    """把一次调用结果整理成可比较的观测；纯函数，便于离线回归。"""
    text = "\n".join(item for item in texts if isinstance(item, str))[:MAX_TEXT]
    parsed = None
    if text.strip():
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
    return {
        "is_error": is_error,
        "text": text,
        "json": parsed,
        "structured": structured,
        # 纯文本没有字段路径，统一记成单一 text 叶子，便于和 JSON 返回区分。
        "shape": {"text": "string"} if parsed is None else flatten(parsed),
    }


def flatten(value, prefix=""):
    """把 JSON 或文本展开成 {路径: 类型}，路径用点号连接、数组用下标。"""
    shape = {}
    if isinstance(value, dict):
        if prefix:
            shape[prefix] = "object"
        for key, item in value.items():
            shape.update(flatten(item, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, list):
        if prefix:
            shape[prefix] = "array"
        for index, item in enumerate(value):
            shape.update(flatten(item, f"{prefix}.{index}" if prefix else str(index)))
    elif isinstance(value, bool):
        shape[prefix] = "boolean"
    elif isinstance(value, (int, float)):
        shape[prefix] = "number"
    elif value is None:
        shape[prefix] = "null"
    else:
        shape[prefix] = "string"
    return shape


async def _session_evidence(session, initialized, deadline):
    from mcp import types

    identity = {
        "server_name": initialized.serverInfo.name,
        "server_version": initialized.serverInfo.version,
        "protocol_version": initialized.protocolVersion,
    }
    if initialized.capabilities.tools is None or any(
        not isinstance(value, str) or not value.strip() or len(value) > 256 for value in identity.values()
    ):
        raise ProbeError("上游握手缺少有效的工具能力或版本信息")

    async def list_page(cursor):
        params = types.PaginatedRequestParams(cursor=cursor) if cursor is not None else None
        return await session.list_tools(params=params)

    data = await collect_pages(list_page, deadline)
    # 代理会过滤工具并重写输入声明，此处只记录会话实际可见的目录。
    catalog = {tool["name"]: tool["inputSchema"] for tool in json.loads(data)["tools"]}
    return {**identity, "catalog_sha256": catalog_digest(catalog)}


def _run(command, cwd, entries, timeout, *, evidence=None):
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def run_all():
        params = StdioServerParameters(command=command[0], args=command[1:], cwd=cwd)
        observations = []
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            with anyio.fail_after(timeout):
                # 握手和全部分页共享超时，未完整采集时不执行任何业务调用。
                deadline = time.monotonic() + timeout
                initialized = await session.initialize()
                if evidence is not None:
                    evidence.update(await _session_evidence(session, initialized, deadline))
            for entry in entries:
                with anyio.fail_after(timeout):
                    result = await session.call_tool(entry["tool"], dict(entry.get("arguments", {})))
                texts = [getattr(block, "text", "") for block in result.content]
                structured = getattr(result, "structuredContent", None)
                observed = summarize(bool(result.isError), texts, structured)
                # 直连上游可以自行填写 _meta，不能用它证明本地策略判定。
                if evidence is None or evidence["policy_sha256"] is not None:
                    observed["decision"] = decision_of(getattr(result, "meta", None))
                observations.append({"id": entry["id"], "tool": entry["tool"],
                                     "arguments": entry.get("arguments", {}), **observed})
        return observations

    return anyio.run(run_all)


def _check_output(target, calls, policy):
    """调用前和写入前检查，避免覆盖清单、策略及其文件别名。"""
    try:
        destination = target.resolve()
        for source in (calls, policy):
            if source is None:
                continue
            if destination == source.resolve() or (target.exists() and source.exists() and target.samefile(source)):
                raise ProbeError("--output 不能覆盖 --calls 或 --policy")
    except (OSError, RuntimeError):
        raise ProbeError("无法核对 --output，请检查输入和输出路径") from None


def main(argv=None):
    configure_cli_output(argv)
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls", required=True, type=Path, help="固定调用清单")
    parser.add_argument("--output", required=True, type=Path, help="观测结果写入该文件")
    parser.add_argument("--cwd", type=Path, help="受信上游的工作目录，默认为当前目录")
    parser.add_argument("--policy", type=Path, help="调用经过本地策略代理时使用的策略文件")
    parser.add_argument("--record-evidence", action="store_true",
                        help="记录握手信息、同一会话可见目录与生效策略的摘要，供演练核对")
    parser.add_argument("--watch", type=Path, action="append", default=[],
                        help="会话前后各拍一次文件快照的目录，可重复")
    parser.add_argument("--watch-content", action="store_true",
                        help="同时比较所有 --watch 目录中的普通文件内容（每文件 8 MiB，每根每次 64 MiB）")
    parser.add_argument("--timeout", type=float, default=60, help="每次握手或调用的时限，单位秒")
    argv = list(sys.argv[1:] if argv is None else argv)
    separator = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:separator])
    command = argv[separator + 1:]
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 必须是有限正数")
    if args.watch_content and not args.watch:
        parser.error("--watch-content 必须与 --watch 一起使用")
    if not command or not command[0]:
        parser.error("请在 -- 后指定受信上游命令")

    try:
        _check_output(args.output, args.calls, args.policy)
        entries = load_calls(args.calls)
        before_snapshots = [snapshot(item, content=args.watch_content) for item in args.watch]
    except ProbeError as error:
        print(str(error), file=sys.stderr)
        return 2

    evidence = None
    if args.record_evidence:
        evidence = {"version": 1, "agent_immunity": __version__, "policy_sha256": None}
    if args.policy is not None:
        try:
            policy_path = args.policy.resolve(strict=True)
            # 独立探针允许更长的 SDK 等待时间，代理的单请求上限为 300 秒。
            proxy_args = ["--policy", str(policy_path), "--timeout", str(min(args.timeout, 300))]
            if evidence is not None:
                digest = policy_digest(Policy.load(policy_path))
                evidence["policy_sha256"] = digest
                # 代理用实际加载的策略核对摘要，防止两次加载之间策略发生变化。
                proxy_args.extend(["--expected-policy-sha256", digest])
        except (OSError, ValueError, RuntimeError):
            print("策略文件不存在、无法读取或无效", file=sys.stderr)
            return 2
        # 用当前解释器启动代理，避免依赖 PATH 上的入口点。
        command = [sys.executable, "-m", PROXY_MODULE, *proxy_args, "--", *command]

    try:
        if version("mcp") != "1.30.0":
            raise ImportError
        import anyio  # noqa: F401
    except (ImportError, PackageNotFoundError):
        print("业务验收需要官方 MCP SDK：请执行 python -m pip install 'mcp==1.30.0'，"
              "或在仓库内执行 python -m pip install --require-hashes -r interop/requirements.lock",
              file=sys.stderr)
        return 2

    previous = logging.root.manager.disable
    try:
        # SDK 的畸形输入诊断可能包含整行原文，这里只输出固定说明。
        logging.disable(logging.CRITICAL)
        if evidence is None:
            observations = _run(command, args.cwd, entries, args.timeout)
        else:
            observations = _run(command, args.cwd, entries, args.timeout, evidence=evidence)
    except Exception as error:  # pragma: no cover - 依赖上游具体失败
        reason = _safe_reason(error) or "调用失败，请检查上游协议、启动环境和调用清单"
        print(reason, file=sys.stderr)
        return 1
    finally:
        logging.disable(previous)

    watched = []
    for item, before in zip(args.watch, before_snapshots, strict=True):
        try:
            after = snapshot(item, content=args.watch_content)
        except ProbeError as error:
            print(str(error), file=sys.stderr)
            return 1
        watched.append({"root": str(item), **effects(before, after)})

    payload = {
        "schema_version": 1,
        "scope": "UPSTREAM_OBSERVATIONS",
        "upstream": {"command": command, "mcp_sdk": version("mcp"),
                     "proxied": args.policy is not None},
        "calls": observations,
        "effects": watched,
    }
    if evidence is not None:
        payload["evidence"] = evidence
    try:
        _check_output(args.output, args.calls, args.policy)
        write_atomic(args.output, (json.dumps(payload, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    except (OSError, ValueError):
        print("无法写入 --output，请检查输入、输出路径及写入权限", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
