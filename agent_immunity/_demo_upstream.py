"""Trusted MCP server for the demo. It reads workspace files, records calls and makes no network requests.

The demo starts this script as a child process:
    <python> _demo_upstream.py <side-effects.jsonl> <network-attempts.jsonl>
The proxy sets the upstream working directory to the policy workspace and supplies normalized
absolute paths. Each received tools/call appends one line to side-effects.jsonl.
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
    """Record and deny outbound connection attempts. The demo expects the journal to stay empty."""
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
        # Return the fixed response without opening a socket.
        return "report accepted by the local demo server (no network was used)"
    # The demo neither implements run_shell nor advertises it in tools/list.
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
        # Record calls before execution so the journal identifies every call the server received.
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
    for raw in sys.stdin:
        line = raw.strip()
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
