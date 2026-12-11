"""发行包验收用的只读 MCP 上游，两版返回相同业务文本及各自的结构化计数。"""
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
