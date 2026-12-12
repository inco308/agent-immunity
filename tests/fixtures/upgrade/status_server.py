"""Read-only MCP server for package checks. Both versions return the same text and their own structured count."""
import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent


service = FastMCP("status-fixture")


@service.tool()
def report_status() -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text='{"status":"ready"}')],
                          structuredContent={"count": int(sys.argv[1])})


if __name__ == "__main__":
    service.run()
