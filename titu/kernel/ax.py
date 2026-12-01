"""Agentic UX (AX) primitives: Live Narration, Structured HITL Action Cards & Mid-Flight Steering."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any


@dataclass(frozen=True)
class ActionCard:
    """Structured HITL confirmation card instead of opaque raw tool payloads."""

    run_id: str
    node_id: str
    agent_role: str
    action: str
    risk_level: str
    summary: str
    payload_preview: dict[str, Any] = field(default_factory=dict)
    options: tuple[str, ...] = ("approve", "edit", "reject")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "node_id": self.node_id,
            "agent_role": self.agent_role,
            "action": self.action,
            "risk_level": self.risk_level,
            "summary": self.summary,
            "payload_preview": self.payload_preview,
            "options": list(self.options),
        }


@dataclass(frozen=True)
class SteerSignal:
    """Mid-flight user redirection injected into an active swarm run without losing checkpoints."""

    run_id: str
    instruction: str
    cancel: bool = False
    timestamp: float = field(default_factory=time.time)


def narrate_step(agent_role: str, action: str, *, target: str | None = None, attempt: int = 1) -> str:
    """Generates crisp 1-line human-readable status updates (Zero Black-Box Silence)."""
    retry_note = f" (retry {attempt - 1})" if attempt > 1 else ""
    if agent_role == "TituCoordinator" and action == "classify_and_plan":
        return f"Titu is routing your request and planning the swarm{retry_note}..."
    if agent_role == "KavachPolicyGuard":
        return f"Kavach is verifying safety and permission boundaries{retry_note}..."
    if agent_role == "SmritiMemoryAgent":
        return f"Smriti is checking your saved personal preferences{retry_note}..."
    if agent_role == "ShodhResearchAgent":
        subject = f" on {target}" if target else ""
        return f"Shodh is researching facts and sources{subject}{retry_note}..."
    if agent_role == "TarkCodeLogicAgent":
        return f"Tark is validating architecture, code, and logic{retry_note}..."
    if agent_role == "DrishtiCriticAgent":
        return f"Drishti is auditing the plan for blind spots and edge cases{retry_note}..."
    if agent_role == "RevisionAgent":
        return f"RevisionAgent is patching feedback from Drishti{retry_note}..."
    if agent_role == "PersonalOpsAgent":
        return f"PersonalOps is preparing your external action draft{retry_note}..."
    if agent_role == "TituVoiceAgent":
        return f"Titu is composing your final reply{retry_note}..."
    return f"{agent_role} is running {action}{retry_note}..."
