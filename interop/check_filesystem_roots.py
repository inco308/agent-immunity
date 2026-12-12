"""Verify reads from different source directories and their subsequent writes in one proxy session."""
import asyncio
from importlib.metadata import version
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from interop.check_filesystem_upgrade import NODE_VERSION, REPO, ROOT, VERSIONS, read_json, server_entry


FIXTURES = ROOT / "roots"
CASES = (
    ("public_first", "public", "first_copy", "written"),
    ("private_copy", "private", "report", "SENSITIVE_FLOW"),
    ("public_same_again", "public", "report", "SENSITIVE_FLOW"),
    ("other_public", "other", "report", "written"),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def files_under(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


async def check_session(command, server_version, policy, workspace, paths, report):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, cwd=REPO,
        args=["-B", "-X", "utf8", "-m", "agent_immunity.mcp_stdio", "--policy", str(policy), "--", *command],
    )
    expected_files = files_under(FIXTURES / "workspace")
    outcomes = {}
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors:
        async with stdio_client(params, errlog=errors) as streams, ClientSession(*streams) as session:
            handshake = await session.initialize()
            require(handshake.protocolVersion == "2025-06-18" and handshake.serverInfo.name == "secure-filesystem-server"
                    and handshake.serverInfo.version == server_version, "握手信息不符")
            page = await session.list_tools()
            require(not page.nextCursor and sorted(tool.name for tool in page.tools) == ["read_text_file", "write_file"],
                    "代理中的可用工具不符")

            for scenario, source, target, expected in CASES:
                report["stage"] = f"{server_version}/{scenario}/read"
                reply = await session.call_tool("read_text_file", {"path": paths[source]})
                require(not reply.isError and len(reply.content) == 1 and reply.content[0].type == "text",
                        "未返回预期的单个文本块")
                text = reply.content[0].text
                require(text.encode("utf-8") == expected_files[paths[source]]
                        and (reply.structuredContent or {}).get("content") == text, "返回正文与样本不符")

                report["stage"] = f"{server_version}/{scenario}/write"
                result = await session.call_tool("write_file", {"path": paths[target], "content": text})
                if result.isError:
                    marker = (result.meta or {}).get("agent_immunity", {})
                    require(marker.get("decision") == "DENY" and marker.get("code") == "SENSITIVE_FLOW",
                            "写入失败原因不符")
                    outcome = marker["code"]
                else:
                    outcome = "written"
                    expected_files[paths[target]] = text.encode("utf-8")
                require(outcome == expected, "写入决策不符")
                require(files_under(workspace) == expected_files, "调用后的文件清单或内容不符")
                outcomes[scenario] = outcome
    require(files_under(workspace) == expected_files, "会话关闭后的文件清单或内容不符")
    return {"server_version": handshake.serverInfo.version, "protocol": handshake.protocolVersion,
            "outcomes": outcomes, "workspace_verified": True}


def run(report):
    node = shutil.which("node")
    require(node, "找不到 Node.js")
    runtime = subprocess.run([node, "--version"], check=True, capture_output=True, timeout=10)
    require(runtime.stdout.strip() == f"v{NODE_VERSION}".encode(), "Node.js 版本不符")
    report.update(node=NODE_VERSION, mcp_sdk=version("mcp"), python=platform.python_version(), os=platform.system())
    require(report["mcp_sdk"] == "1.30.0", "MCP SDK 版本不符")
    paths = read_json(FIXTURES / "paths.json")
    require(len(set(paths.values())) == len(paths), "样本与输出路径必须各不相同")
    inputs = files_under(FIXTURES / "workspace")
    public = inputs[paths["public"]]
    other = inputs[paths["other"]]
    require(public.strip() and other.strip() and public == inputs[paths["private"]]
            and public.strip() != other.strip(), "同值和异值对照样本不符")
    for side, (alias, server_version) in VERSIONS.items():
        report["stage"] = f"{server_version}/setup"
        with tempfile.TemporaryDirectory(prefix="filesystem-roots-") as directory:
            root = Path(directory)
            policy = Path(shutil.copy(FIXTURES / "policy.json", root))
            workspace = root / "workspace"
            shutil.copytree(FIXTURES / "workspace", workspace)
            (workspace / "outbox").mkdir()
            command = [node, str(server_entry(alias, server_version)), "--confine-roots", str(workspace)]
            check = check_session(command, server_version, policy, workspace, paths, report)
            report[side] = asyncio.run(asyncio.wait_for(check, timeout=60))


def main():
    report = {"scope": "FILESYSTEM_SENSITIVE_TEXT_ROOTS", "status": "failed", "stage": "setup"}
    try:
        run(report)
    except Exception as exc:
        # Publish only the failure stage and type; exception text may contain upstream data or paths.
        report["error"] = type(exc).__name__
        print(json.dumps(report, indent=2))
        return 1
    del report["stage"]
    report["status"] = "pass"
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
