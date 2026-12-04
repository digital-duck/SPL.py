"""SPL 3.0 MCP bridge — connect to MCP tool servers from SPL workflows.

Provides two integration paths:

1. ``CREATE TOOL_API ... AS MCP $$ config $$`` — individual tool binding
2. ``IMPORT MCP "name" FROM "command"`` — bulk tool discovery

Both paths register async callables into the executor's FunctionRegistry,
so MCP tools are invoked via CALL exactly like Python tools.

The MCP client itself is dd-mcp (shared with graflang's ``RUN executor: mcp``);
this module keeps SPL's interface to it. Requires: ``pip install 'spl-llm[mcp]'``
(optional dependency).
"""

from __future__ import annotations

from spl3.logging_config import get_logger
from dataclasses import dataclass, field
from typing import Any

_log = get_logger("mcp_bridge")

try:
    from dd_mcp import MCPPool, ServerConfig
    MCP_AVAILABLE = True
except ImportError:
    MCP_AVAILABLE = False

CALL_TIMEOUT = 600.0        # seconds a tool call may take (the bridge had no limit before dd-mcp)
STARTUP_TIMEOUT = 120.0     # seconds to start a server (an `npx` server may download itself first)


def _require_mcp() -> None:
    if not MCP_AVAILABLE:
        raise RuntimeError(
            "MCP support requires the 'dd-mcp' package. "
            "Install it with: pip install 'spl-llm[mcp]' or pip install dd-mcp"
        )


@dataclass
class MCPServerHandle:
    """A started MCP server: its name, command and the tools it offers."""
    name: str
    command: str
    tool_names: list[str] = field(default_factory=list)


class MCPServerPool:
    """Manages MCP server lifecycles for one executor run (a dd-mcp pool underneath)."""

    def __init__(self) -> None:
        self._pool: Any = None
        self._handles: dict[str, MCPServerHandle] = {}

    async def get_or_start(self, name: str, command: str) -> MCPServerHandle:
        if name in self._handles:
            return self._handles[name]
        _require_mcp()
        if self._pool is None:
            self._pool = MCPPool([])
        self._pool.add_server(ServerConfig(name=name, command=command,
                                           timeout=CALL_TIMEOUT, startup_timeout=STARTUP_TIMEOUT))
        tools = await self._pool.list_tools(name)
        handle = MCPServerHandle(name=name, command=command, tool_names=[t.name for t in tools])
        self._handles[name] = handle
        _log.info(
            "MCP server '%s' started (%d tools): %s",
            name, len(handle.tool_names), ", ".join(handle.tool_names),
        )
        return handle

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> str:
        if server_name not in self._handles or self._pool is None:
            raise RuntimeError(f"MCP server '{server_name}' is not connected")
        result = await self._pool.call_tool(server_name, tool_name, arguments)
        if result.is_error:
            return f"error: {result.text or 'MCP tool returned an error'}"
        return result.text

    async def shutdown(self) -> None:
        pool, self._pool = self._pool, None
        self._handles.clear()
        if pool is not None:
            await pool.aclose()
            _log.debug("MCP servers shut down")


def parse_mcp_config(body: str) -> dict[str, str]:
    """Parse the $$ body $$ of a CREATE TOOL_API ... AS MCP declaration.

    Accepted formats::

        server_name: "command string"

    or multi-line key: value::

        server: "command string"
        tool: "mcp_tool_name"

    Returns dict with keys: 'server', 'command', and optionally 'tool'.
    """
    config: dict[str, str] = {}
    for line in body.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip().strip("\"'")
        config[key] = val

    if "server" not in config:
        # Single-line shorthand:  name: "command"
        for line in body.strip().splitlines():
            line = line.strip()
            if ":" in line:
                key, _, val = line.partition(":")
                config["server"] = key.strip()
                config["command"] = val.strip().strip("\"'")
                break

    if "command" not in config and "server" in config:
        config.setdefault("command", config.get("server", ""))

    return config


def make_mcp_tool_callable(pool: MCPServerPool, server_name: str, tool_name: str):
    """Create an async callable that wraps MCPServerPool.call_tool."""
    async def _call_mcp_tool(*args: str, **kwargs: str) -> str:
        arguments: dict[str, Any] = {}
        arguments.update(kwargs)
        for i, val in enumerate(args):
            arguments[f"arg{i}"] = val
        return await pool.call_tool(server_name, tool_name, arguments)

    _call_mcp_tool.__name__ = tool_name
    _call_mcp_tool.__qualname__ = f"mcp.{server_name}.{tool_name}"
    return _call_mcp_tool
