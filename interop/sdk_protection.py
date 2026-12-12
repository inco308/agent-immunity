"""Use the official SDK to check startup protection on the first call of two independent proxy sessions."""
import base64
from datetime import timedelta
import json
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


async def verify_protection(repo, policy, server, workspace, journal, origin, received, secret, errors):
    """Use public synthetic values and verify the upstream journal and loopback receiver independently."""
    name = "AI_INTEROP_TOKEN"
    parameters = StdioServerParameters(
        command=sys.executable, cwd=repo, env={name: secret},
        args=["-X", "utf8", "-m", "agent_immunity.mcp_stdio", "--policy", str(policy),
              "--protect-env", name, "--", sys.executable, "-X", "utf8", str(server),
              "--workspace", str(workspace), "--journal", str(journal), "--allowed-origin", origin],
    )
    target = origin + "/session-limit"
    private = base64.b64encode(secret.encode()).decode()
    public = base64.b64encode((secret[:-1] + ("X" if secret[-1] != "X" else "Y")).encode()).decode()
    expected = list(received)
    sessions = set()
    _require(not journal.exists(), "启动保护测试要求独立日志")
    with anyio.fail_after(60):
        for _ in range(2):
            original = journal.read_bytes() if journal.exists() else b""
            async with stdio_client(parameters, errlog=errors) as streams, ClientSession(
                    *streams, read_timeout_seconds=timedelta(seconds=15)) as client:
                _require((await client.initialize()).protocolVersion == "2025-06-18", "协议协商不符")
                denied = await client.call_tool("publish_report", {"url": target, "payload": private})
                _require(denied.isError and (denied.meta or {}).get("agent_immunity") == {
                    "decision": "DENY", "code": "SENSITIVE_FLOW",
                }, "首个请求未按凭证流转规则拒绝")
                _require((journal.read_bytes() if journal.exists() else b"") == original and received == expected,
                         "拒绝后上游或接收器记录变化")
                reply = await client.call_tool("publish_report", {"url": target, "payload": public})
                result = reply.structuredContent or {}
                _require(not reply.isError and result.get("status") == 200, "公开对照未正常发送")
                session = result["session_id"]
                _require(isinstance(session, str) and session and session not in sessions, "上游会话未切换")
                sessions.add(session)
            expected.append({"path": "/session-limit", "body": public.encode()})
            log = journal.read_bytes()
            lines = log[len(original):].splitlines()
            _require(log.startswith(original) and len(lines) == 1 and received == expected, "收尾时独立记录不符")
            row = json.loads(lines[0])
            _require(row["session_id"] == session and row["tool"] == "publish_report", "上游记录与业务响应不符")
    return {"sessions": len(sessions), "denied_first_calls": len(sessions),
            "public_posts": len(sessions), "credential_reads": 0, "denial_code": "SENSITIVE_FLOW"}
