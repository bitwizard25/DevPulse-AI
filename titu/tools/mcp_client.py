"""Lightweight JSON-RPC 2.0 MCP Client Bridge (HTTP + pluggable transport)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable
import urllib.request

from .registry import ToolRegistry, ToolSpec

RPCTransport = Callable[[dict[str, Any]], dict[str, Any]]


def make_http_mcp_transport(endpoint: str, *, headers: dict[str, str] | None = None, timeout: float = 15.0) -> RPCTransport:
    def _send(payload: dict[str, Any]) -> dict[str, Any]:
        raw = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=raw,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    return _send


class MCPClientBridge:
    """Connects Titu to any JSON-RPC 2.0 MCP server (Gmail, Calendar, GitHub, etc.)."""

    def __init__(self, server_name: str, transport: RPCTransport) -> None:
        self.server_name = server_name
        self.transport = transport
        self._id = 0

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    async def rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        req = {"jsonrpc": "2.0", "id": self._next_id(), "method": method, "params": params or {}}
        resp = await asyncio.to_thread(self.transport, req)
        if "error" in resp and resp["error"]:
            raise RuntimeError(f"MCP error from {self.server_name}: {resp['error']}")
        return resp.get("result", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self.rpc("tools/list")
        return list(result.get("tools", []))

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await self.rpc("tools/call", {"name": name, "arguments": arguments})
        return result if isinstance(result, dict) else {"result": result}

    async def mount_into_registry(self, registry: ToolRegistry, *, default_risk: str = "HIGH") -> list[str]:
        """Discovers MCP tools and registers them into Titu's ToolRegistry with Kavach protection."""
        discovered = await self.list_tools()
        mounted: list[str] = []
        for item in discovered:
            remote_name = item["name"]
            local_name = f"mcp_{self.server_name}_{remote_name}"
            desc = item.get("description", f"MCP tool {remote_name} on {self.server_name}")
            risk = "LOW" if any(remote_name.startswith(p) for p in ("list_", "get_", "search_", "read_")) else default_risk

            async def _handler(args: dict[str, Any], _rn: str = remote_name) -> dict[str, Any]:
                return await self.call_tool(_rn, args)

            registry.register(ToolSpec(name=local_name, description=desc, handler=_handler, risk_level=risk))
            mounted.append(local_name)
        return mounted
