"""A small MCP server for tests/test_mcp_bridge.py, on the MCP SDK 1.x (FastMCP) or 2.x (MCPServer). Runs over stdio.

The bridge passes positional CALL arguments as arg0, arg1, ..., so the tools take those names."""
from __future__ import annotations

try:
    from mcp.server.fastmcp import FastMCP as Server
    from mcp.server.fastmcp.exceptions import ToolError
except ImportError:
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError

mcp = Server("demo")


@mcp.tool()
def add(arg0: str, arg1: str) -> str:
    """Add two numbers given as text."""
    return str(float(arg0) + float(arg1))


@mcp.tool()
def shout(arg0: str) -> str:
    """Upper-case the text."""
    return arg0.upper()


@mcp.tool()
def refuse(arg0: str = "") -> str:
    """Always reports an error."""
    raise ToolError("refused")


if __name__ == "__main__":
    mcp.run()
