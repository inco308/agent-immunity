"""Check installed proxy replies, protected environment handling and upstream execution."""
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
DESCRIPTION = "写入状态报告 · café"
SUCCESS = {"content": [{"type": "text", "text": "written"}], "structuredContent": {"状态": "已写入"}, "isError": False}
UPSTREAM_ERROR = {"content": [{"type": "text", "text": "空报告：请先填写内容。"}],
                  "structuredContent": {"状态": "未写入"}, "isError": True}


def upstream(interrupt):
    # Record only variable presence, methods and IDs. Keep unexpected arguments out of the log.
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
            elif method == "tools/list":
                result = {"tools": [{"name": "write_file", "description": DESCRIPTION,
                                     "inputSchema": {"type": "object"}}]}
            elif method == "tools/call":
                target = Path.cwd() / "report.txt"
                arguments = request["params"]["arguments"]
                if request["params"]["name"] != "write_file" or arguments.get("path") != str(target):
                    return 1
                if interrupt:
                    return 0
                if arguments["content"] == "public":
                    target.write_text(arguments["content"], encoding="utf-8")
                    result = SUCCESS
                elif arguments["content"] == "":
                    result = UPSTREAM_ERROR
                else:
                    return 1
            else:
                return 1
            print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
    return 0


def exchange(client, frames, method, params, request_id=None, *, reply_key="result"):
    request = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        request["id"] = request_id
    client.stdin.write(json.dumps(request).encode() + b"\n")
    client.stdin.flush()
    if request_id is None:
        return None
    frame = client.stdout.readline()
    frames.append(frame)
    reply = json.loads(frame)
    if (set(reply) != {"jsonrpc", "id", reply_key} or reply["jsonrpc"] != "2.0"
            or type(reply["id"]) is not int or reply["id"] != request_id):
        raise ValueError("Unexpected protocol reply from the installed proxy")
    return reply[reply_key]


def check(proxy, language, *, interrupt):
    workspace = Path(f"proxy-workspace-{language}-{'interrupted' if interrupt else 'normal'}")
    workspace.mkdir()
    policy = {"version": 1, "workspace": str(workspace), "tools": {"write_file": {
        "capabilities": ["write"], "roots": ["."], "path_fields": ["path"],
        "parameters": {"path": "string", "content": "string"}}}}
    Path("protected.json").write_text(json.dumps(policy), encoding="utf-8")
    token = secrets.token_hex(16)
    command = [proxy, "proxy", "--lang", language, "--policy", "protected.json", "--protect-env", PROTECTED,
               "--", sys.executable, "-I", str(Path(__file__).resolve()), "--upstream"]
    if interrupt:
        command.append("--interrupt")
    env = {**os.environ, PROTECTED: token, PUBLIC: "kept"}
    frames = []
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as client:
        deadline = Timer(30, client.kill)
        deadline.start()
        try:
            ready = exchange(client, frames, "initialize", {"protocolVersion": VERSION, "capabilities": {},
                                                     "clientInfo": INFO}, 1)
            if ready["protocolVersion"] != VERSION or ready["serverInfo"] != INFO or "tools" not in ready["capabilities"]:
                raise ValueError("The installed proxy did not complete the handshake")
            exchange(client, frames, "notifications/initialized", {})
            catalog = exchange(client, frames, "tools/list", {}, 2)
            tool, = catalog["tools"]
            if tool["name"] != "write_file" or tool["description"] != DESCRIPTION:
                raise ValueError("The installed proxy did not preserve the upstream tool description")
            args = {"name": "write_file", "arguments": {"path": "report.txt", "content": token}}
            denied = exchange(client, frames, "tools/call", args, 3)
            if (denied["isError"] is not True or token in json.dumps(denied)
                    or denied["content"] != [{"type": "text", "text": "The arguments matched a protected credential "
                                              "or credential pattern. The call was not forwarded."}]
                    or denied["_meta"]["agent_immunity"] != {"decision": "DENY", "code": "SENSITIVE_FLOW"}):
                raise ValueError("The installed proxy did not deny the first protected value as expected")
            args["arguments"]["content"] = "public"
            if interrupt:
                error = exchange(client, frames, "tools/call", args, 4, reply_key="error")
                if (error["code"] != -32003
                        or error["data"] != {"agent_immunity": {"outcome": "unknown", "automatic_retry": False}}
                        or error["data"]["agent_immunity"]["automatic_retry"] is not False
                        or not error["message"].endswith("The tool call outcome is unknown. "
                                                         "Check the actual operation status. Do not retry automatically.")):
                    raise ValueError("A lost response did not preserve the unknown-outcome contract")
            else:
                if exchange(client, frames, "tools/call", args, 4) != SUCCESS:
                    raise ValueError("The public write did not succeed through the installed proxy")
                args["arguments"]["content"] = ""
                if exchange(client, frames, "tools/call", args, 5) != UPSTREAM_ERROR:
                    raise ValueError("The installed proxy changed an upstream tool error")
            client.stdin.close()
            if client.wait() != int(interrupt) or client.stdout.read() or client.stderr.read():
                raise ValueError("The installed proxy did not shut down cleanly")
        finally:
            deadline.cancel()
            if client.poll() is None:
                client.kill()
    events = (workspace / "events.jsonl").read_text(encoding="utf-8").splitlines()
    expected = [[False, True], ["initialize", 1], ["notifications/initialized", None], ["tools/list", 2], ["tools/call", 4]]
    if not interrupt:
        expected.append(["tools/call", 5])
    report = workspace / "report.txt"
    if [json.loads(line) for line in events] != expected or (not interrupt and report.read_text(encoding="utf-8") != "public"):
        raise ValueError("The upstream environment, dispatch journal or file content did not match")
    return frames


if __name__ == "__main__":
    if sys.argv[1] == "--upstream":
        raise SystemExit(upstream("--interrupt" in sys.argv[2:]))
    for interrupted in (False, True):
        if check(sys.argv[1], "en", interrupt=interrupted) != check(sys.argv[1], "zh", interrupt=interrupted):
            raise ValueError("The installed proxy emitted different protocol bytes across operator languages")
