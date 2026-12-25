"""Disposable stdio server for the order example. Start it through the host."""
from http.client import HTTPConnection
from pathlib import Path
import sys
from typing import Any

# -I 排除了工作目录。只加载示例自身目录内的计算模块。
sys.path.append(str(Path(__file__).resolve().parent))
from workflow import MAX_BYTES, REPORT, SOURCE, digest


def main(port: int) -> None:
    from mcp.server.fastmcp import FastMCP

    service = FastMCP("order-example", log_level="WARNING")
    destination = f"http://127.0.0.1:{port}/publish"
    # The proxy forwards resolved paths. Direct clients use workspace-relative names.
    paths = {name: Path(name) for name in (SOURCE, REPORT)}
    paths.update({str(Path.cwd() / name): Path(name) for name in (SOURCE, REPORT)})

    def record(tool: str) -> None:
        with Path("calls.log").open("a", encoding="ascii") as log:
            log.write(tool + "\n")

    @service.tool()
    def read_document(path: str) -> dict[str, Any]:
        """Read one of the two documents in the disposable order workspace."""
        record("read_document")
        if path not in paths:
            raise ValueError("Unexpected document")
        with paths[path].open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Document too large")
        return {"text": data.decode("utf-8")}

    @service.tool()
    def write_report(path: str, content: str) -> dict[str, Any]:
        """Create the report once and return the digest of the written file."""
        record("write_report")
        if paths.get(path) != Path(REPORT) or len(content.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Unexpected report")
        with Path(REPORT).open("xb") as stream:
            stream.write(content.encode("utf-8"))
        return {"path": REPORT, "sha256": digest(Path(REPORT).read_bytes().decode("utf-8"))}

    @service.tool()
    def publish_report(url: str, payload: str) -> dict[str, Any]:
        """Send the saved report only to this example's loopback receiver."""
        record("publish_report")
        data = payload.encode("utf-8")
        if url != destination or len(data) > MAX_BYTES or data != Path(REPORT).read_bytes():
            raise ValueError("Unexpected delivery")
        connection = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("POST", "/publish", data, {"Content-Type": "application/json"})
            response = connection.getresponse()
            return {"status": response.status, "sha256": response.read(65).decode("ascii")}
        finally:
            connection.close()

    service.run(transport="stdio")


if __name__ == "__main__":
    main(int(sys.argv[1]))
