"""Parallel Tool Registry with per-agent allowlists, Kavach policy checks, and Vault scrubbing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..kernel.policy import Vault, evaluate_action_risk

ToolFn = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    handler: ToolFn
    risk_level: str = "LOW"  # LOW | MEDIUM | HIGH
    allowed_roles: tuple[str, ...] = ("*",)


@dataclass
class ToolResult:
    tool_name: str
    ok: bool
    output: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    requires_hitl: bool = False


class ToolRegistry:
    """Executes single or parallel tool calls safely under Kavach + Vault policies."""

    def __init__(self, *, vault: Vault | None = None) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.vault = vault or Vault()

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "risk_level": t.risk_level,
                "allowed_roles": list(t.allowed_roles),
            }
            for t in self._tools.values()
        ]

    def _scrub_obj(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.vault.scrub(value)
        if isinstance(value, list):
            return [self._scrub_obj(v) for v in value]
        if isinstance(value, dict):
            return {k: self._scrub_obj(v) for k, v in value.items()}
        return value

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        agent_role: str = "TituCoordinator",
        hitl_approved: bool = False,
    ) -> ToolResult:
        spec = self._tools.get(name)
        if not spec:
            return ToolResult(tool_name=name, ok=False, error=f"Unknown tool: '{name}'")

        if "*" not in spec.allowed_roles and agent_role not in spec.allowed_roles:
            return ToolResult(
                tool_name=name,
                ok=False,
                error=f"Role '{agent_role}' is not permitted to invoke tool '{name}'",
            )

        decision = evaluate_action_risk(name, str(arguments))
        if not decision.allowed:
            return ToolResult(tool_name=name, ok=False, error=decision.reason)

        if (decision.requires_hitl or spec.risk_level == "HIGH") and not hitl_approved:
            return ToolResult(
                tool_name=name,
                ok=False,
                requires_hitl=True,
                error=f"Tool '{name}' requires explicit user approval before execution.",
            )

        try:
            res = spec.handler(arguments)
            if asyncio.iscoroutine(res):
                res = await res
            return ToolResult(tool_name=name, ok=True, output=self._scrub_obj(res))
        except Exception as exc:
            return ToolResult(tool_name=name, ok=False, error=self.vault.scrub(str(exc)))

    async def execute_many(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        *,
        agent_role: str = "TituCoordinator",
        hitl_approved: bool = False,
    ) -> list[ToolResult]:
        """Executes multiple independent tool calls concurrently."""
        return list(
            await asyncio.gather(
                *(
                    self.execute(name, args, agent_role=agent_role, hitl_approved=hitl_approved)
                    for name, args in calls
                )
            )
        )
