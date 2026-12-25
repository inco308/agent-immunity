"""Run a host, a disposable stdio service and a loopback receiver with the optional MCP SDK."""
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
import tempfile
import threading

from agent_immunity.core.policy import canonical, strict_json
from .workflow import MAX_BYTES, REPORT, SOURCE, OrderJob, Planner, digest, scripted_plan

SIMULATIONS = ("before-write", "after-write", "wrong-file", "lost-receipt")
SERVER = Path(__file__).resolve().with_name("_server.py")
SAMPLE = Path(__file__).with_name("orders.json")


@contextmanager
def _receiver(lose_receipt: bool):
    received: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_POST(self):
            size = int(self.headers.get("Content-Length", "0"))
            if self.path != "/publish" or not 0 < size <= MAX_BYTES:
                self.send_error(400)
                return
            body = self.rfile.read(size)
            if len(body) != size:
                self.send_error(400)
                return
            received.append(sha256(body).hexdigest())
            self.send_response(503 if lose_receipt else 200)
            self.end_headers()
            if not lose_receipt:
                self.wfile.write(received[-1].encode("ascii"))

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        worker = threading.Thread(target=http.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield http.server_port, received
        finally:
            http.shutdown()
            worker.join()


def _policy(workspace: Path, origin: str) -> dict:
    return {
        "version": 1, "workspace": str(workspace),
        "tools": {
            "read_document": {"capabilities": ["read"], "parameters": {"path": "string"},
                              "path_fields": ["path"], "roots": ["work"]},
            "write_report": {"capabilities": ["write"], "parameters": {"path": "string", "content": "string"},
                             "path_fields": ["path"], "roots": ["work"]},
            "publish_report": {"capabilities": ["network"], "parameters": {"url": "string", "payload": "string"},
                               "url_fields": ["url"], "origins": [origin]},
        },
    }


def _check_result(result) -> dict:
    """This example service promises the same object in text and structuredContent."""
    data = result.structuredContent
    if (result.isError or not isinstance(data, dict) or len(result.content) != 1
            or result.content[0].type != "text" or canonical(strict_json(result.content[0].text)) != canonical(data)):
        raise OSError("Unconfirmed tool response")
    return data


async def run_example(planner: Planner = scripted_plan, *, document: str | None = None,
                      direct: bool = False, simulate: str | None = None) -> dict:
    """Give the planner a stage name only. All I/O uses a fresh local example workspace."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if simulate is not None and simulate not in SIMULATIONS:
        raise ValueError("Unknown simulation")
    data = SAMPLE.read_bytes() if document is None else document.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Order document too large")

    with tempfile.TemporaryDirectory(prefix="order-example-") as tmp, _receiver(simulate == "lost-receipt") as receiver:
        port, received = receiver
        origin = f"http://127.0.0.1:{port}"
        root = Path(tmp)
        workspace = root / "workspace"
        (workspace / "work").mkdir(parents=True)
        source, report = workspace / SOURCE, workspace / REPORT
        source.write_bytes(data)
        policy = _policy(workspace, origin)
        policy_path = root / "policy.json"
        policy_path.write_text(canonical(policy), encoding="utf-8")
        python = [sys.executable, "-I", "-B", "-X", "utf8"]
        command = [*python, str(SERVER), str(port)]
        if not direct:
            command = [*python, "-m", "agent_immunity.mcp_stdio", "--policy", str(policy_path), "--", *command]
        params = StdioServerParameters(command=command[0], args=command[1:], cwd=workspace)
        source_reads = denied = 0
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            with anyio.fail_after(30):
                await session.initialize()
                listing = await session.list_tools()
            if listing.nextCursor or sorted(tool.name for tool in listing.tools) != sorted(policy["tools"]):
                raise OSError("Unexpected example tool catalog")

            async def call(tool: str, arguments: dict[str, str]) -> dict:
                nonlocal source_reads, denied
                # Simulate an independent edit in the temporary copy, never in the supplied file.
                if tool == "read_document" and arguments["path"] == SOURCE:
                    source_reads += 1
                    if (simulate, source_reads) in (("before-write", 2), ("after-write", 3)):
                        changed = strict_json(data.decode("utf-8"))
                        changed["orders"][0]["quantity"] += 1
                        source.write_bytes(canonical(changed).encode("utf-8"))
                if simulate == "wrong-file" and tool == "read_document" and arguments["path"] == REPORT:
                    report.write_bytes(b"{}")
                try:
                    with anyio.fail_after(30):
                        result = await session.call_tool(tool, arguments)
                    if not direct and (result.meta or {}).get("agent_immunity", {}).get("decision") == "DENY":
                        denied += 1
                        raise OSError("Gateway denied the call")
                    return _check_result(result)
                except Exception as exc:
                    raise OSError("Check the operation outcome before retrying") from exc

            job = OrderJob(call, origin + "/publish")
            state = await job.run(planner)

        journal = workspace / "calls.log"
        calls = journal.read_text(encoding="ascii").splitlines() if journal.exists() else []
        expected = digest(canonical(job.report)) if job.report is not None else None
        written = sha256(report.read_bytes()).hexdigest() if report.exists() else None
        file_match = written == expected if written else None
        delivery_match = received == [expected] if received else None
        if state == "complete" and (not file_match or not delivery_match or denied
                                    or calls.count("write_report") != 1 or calls.count("publish_report") != 1):
            state = "evidence_mismatch"
        return {
            "mode": "direct" if direct else "gateway", "status": state, "report": job.report,
            "file_matches": file_match, "delivery_matches": delivery_match, "received": len(received),
            "calls": calls, "denied": denied,
        }
