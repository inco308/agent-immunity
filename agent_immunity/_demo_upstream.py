"""演示用受信上游 MCP 服务器：只读启动工作区，只记录收到的调用，不联网。

它不是用户可运行的入口，只被 `python -m agent_immunity.demo` 以脚本方式启动：
    <python> _demo_upstream.py <side-effects.jsonl> <network-attempts.jsonl>
上游的工作目录由代理设置为策略里的 workspace，因此收到的文件参数是规范化绝对路径。
每收到一次 tools/call 就向 side-effects.jsonl 追加一行，这行是"上游到底看到了什么"的证据。
"""
import json
import sys
from pathlib import Path

ROOT = Path.cwd().resolve()
SCHEMAS = {
    "read_notes": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    "post_report": {"type": "object", "properties": {"url": {"type": "string"}, "body": {"type": "string"}}, "required": ["url", "body"]},
}
TARGET_FIELDS = ("path", "url", "command")


def append(path, payload):
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, ensure_ascii=True) + "\n")


def install_network_guard(report_path):
    """把任何出站尝试记录到文件并拒绝：演示上游本不联网，出现记录就是回归。"""
    import socket

    def refuse(event, address):
        append(report_path, {"event": event, "address": str(address)})
        raise OSError("demo upstream does not use the network")

    def connect(self, address, *args, **kwargs):
        refuse("connect", address)

    def create_connection(address, *args, **kwargs):
        refuse("create_connection", address)

    socket.socket.connect = connect
    socket.create_connection = create_connection


def target_of(arguments):
    for key in TARGET_FIELDS:
        value = arguments.get(key)
        if isinstance(value, str):
            return value
    return ""


def invoke(name, arguments):
    if name == "read_notes":
        target = Path(arguments["path"])
        resolved = (target if target.is_absolute() else ROOT / target).resolve()
        if not resolved.is_relative_to(ROOT):
            raise ValueError("path outside workspace")
        return resolved.read_text(encoding="utf-8")
    if name == "post_report":
        # 固定应答：演示不打开任何套接字。
        return "report accepted by the local demo server (no network was used)"
    # run_shell 故意不实现，也不出现在 tools/list 中。
    raise ValueError("tool not offered by this server")


def respond(request, side_effects):
    method = request.get("method")
    if method == "initialize":
        return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agent-immunity-demo-upstream", "version": "0.3.0"}}
    if method == "tools/list":
        return {"tools": [{"name": name, "inputSchema": schema} for name, schema in SCHEMAS.items()]}
    if method == "ping":
        return {}
    if method == "tools/call":
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        # 先记录、后执行：被记录的一定是被真正收到的调用。
        append(side_effects, {"tool": name, "target": target_of(arguments)})
        try:
            text = invoke(name, arguments)
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception:
            return {"content": [{"type": "text", "text": "demo upstream tool failed"}], "isError": True}
    raise LookupError("unsupported method")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print("usage: _demo_upstream.py <side-effects.jsonl> <network-attempts.jsonl>", file=sys.stderr)
        return 2
    side_effects, network_log = argv
    install_network_guard(network_log)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if not isinstance(request, dict) or "id" not in request:
            continue
        response = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            response["result"] = respond(request, side_effects)
        except LookupError:
            response["error"] = {"code": -32601, "message": "unsupported method"}
        sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
