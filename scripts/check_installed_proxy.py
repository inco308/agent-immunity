"""用已安装的代理和独立上游核对首次保护、环境过滤和拒绝后的真实执行。"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Timer

PROTECTED = "AI_DIST_PROTECTED"
PUBLIC = "AI_DIST_PUBLIC"
VERSION = "2025-06-18"
INFO = {"name": "install-check", "version": "1"}
WORKSPACE = Path("proxy-workspace")


def upstream():
    # 只记录变量存在性、方法和 ID。即使收到意外请求，也不把调用参数复制到日志。
    with Path("events.jsonl").open("x", encoding="utf-8") as events:
        print(json.dumps([PROTECTED in os.environ, os.environ.get(PUBLIC) == "kept"]), file=events, flush=True)
        for line in sys.stdin:
            request = json.loads(line)
            method = request["method"]
            print(json.dumps([method, request.get("id")]), file=events, flush=True)
            if method == "initialize":
                result = {"protocolVersion": VERSION, "capabilities": {"tools": {}}, "serverInfo": INFO}
            elif method == "notifications/initialized":
                continue
            elif method == "tools/call":
                target = Path.cwd() / "report.txt"
                expected = {"name": "write_file", "arguments": {"path": str(target), "content": "public"}}
                if request["params"] != expected:
                    return 1
                target.write_text(request["params"]["arguments"]["content"], encoding="utf-8")
                result = {"content": [{"type": "text", "text": "written"}], "isError": False}
            else:
                return 1
            print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
    return 0


def exchange(client, method, params, request_id=None):
    request = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        request["id"] = request_id
    client.stdin.write(json.dumps(request).encode() + b"\n")
    client.stdin.flush()
    if request_id is None:
        return None
    reply = json.loads(client.stdout.readline())
    if (set(reply) != {"jsonrpc", "id", "result"} or reply["jsonrpc"] != "2.0"
            or type(reply["id"]) is not int or reply["id"] != request_id):
        raise ValueError("安装后收到异常协议响应")
    return reply["result"]


def check(proxy):
    WORKSPACE.mkdir()
    policy = {"version": 1, "workspace": str(WORKSPACE), "tools": {"write_file": {
        "capabilities": ["write"], "roots": ["."], "path_fields": ["path"],
        "parameters": {"path": "string", "content": "string"}}}}
    Path("protected.json").write_text(json.dumps(policy), encoding="utf-8")
    token = secrets.token_hex(16)
    command = [proxy, "proxy", "--policy", "protected.json", "--protect-env", PROTECTED,
               "--", sys.executable, "-I", str(Path(__file__).resolve()), "--upstream"]
    env = {**os.environ, PROTECTED: token, PUBLIC: "kept"}
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as client:
        deadline = Timer(30, client.kill)
        deadline.start()
        try:
            ready = exchange(client, "initialize", {"protocolVersion": VERSION, "capabilities": {},
                                                     "clientInfo": INFO}, 1)
            if ready["protocolVersion"] != VERSION or ready["serverInfo"] != INFO or "tools" not in ready["capabilities"]:
                raise ValueError("安装后握手失败")
            exchange(client, "notifications/initialized", {})
            args = {"name": "write_file", "arguments": {"path": "report.txt", "content": token}}
            denied = exchange(client, "tools/call", args, 2)
            if (denied["isError"] is not True or token in json.dumps(denied)
                    or denied["_meta"]["agent_immunity"] != {"decision": "DENY", "code": "SENSITIVE_FLOW"}):
                raise ValueError("安装后首次敏感调用未正确拒绝")
            args["arguments"]["content"] = "public"
            allowed = exchange(client, "tools/call", args, 3)
            if allowed != {"content": [{"type": "text", "text": "written"}], "isError": False}:
                raise ValueError("安装后公开调用未成功")
            client.stdin.close()
            if client.wait() != 0 or client.stdout.read():
                raise ValueError("安装后代理未正常收尾")
        finally:
            deadline.cancel()
            if client.poll() is None:
                client.kill()
    events = (WORKSPACE / "events.jsonl").read_text(encoding="utf-8").splitlines()
    if ([json.loads(line) for line in events] != [[False, True], ["initialize", 1],
                                                ["notifications/initialized", None], ["tools/call", 3]]
            or (WORKSPACE / "report.txt").read_text(encoding="utf-8") != "public"):
        raise ValueError("安装后上游环境、调用日志或文件内容不符")


if __name__ == "__main__":
    if sys.argv[1] == "--upstream":
        raise SystemExit(upstream())
    check(sys.argv[1])
