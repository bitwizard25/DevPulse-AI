"""Complexity Router — escalates to the 4-Agent Parallel Council only when earned."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class ExecutionTier(str, Enum):
    FAST_SINGLE = "fast_single"          # Simple Q&A, quick reminders, memory saves
    WORKFLOW_HITL = "workflow_hitl"      # External personal ops (email, calendar, deploy)
    PARALLEL_COUNCIL = "parallel_council"  # Deep research, comparisons, multi-file builds


@dataclass(frozen=True)
class RoutePlan:
    tier: ExecutionTier
    reason: str
    targets: tuple[str, ...] = ()
    suggested_roles: tuple[str, ...] = ()


def extract_comparison_targets(goal: str) -> tuple[str, ...]:
    m = re.search(r"(?:compare|research|benchmark)\s+(.+?)(?:\s+for\b|\s+on\b|\s+in\b|$)", goal, flags=re.IGNORECASE)
    if not m:
        return ()
    parts = [p.strip(" .,:;") for p in re.split(r",|\band\b|\bvs\.?\b", m.group(1), flags=re.IGNORECASE) if p.strip(" .,:;")]
    return tuple(parts[:4]) if len(parts) >= 2 else ()


def route_complexity(goal: str) -> RoutePlan:
    low = (goal or "").lower()
    targets = extract_comparison_targets(goal)

    if targets or any(k in low for k in ("compare ", "research ", "architecture", "build ", "scaffold ", "refactor", "debate", "security review", "audit")):
        return RoutePlan(
            tier=ExecutionTier.PARALLEL_COUNCIL,
            reason="Complex analytical, multi-target, or build task routed to 4-Agent Parallel Council.",
            targets=targets,
            suggested_roles=("TituCoordinator", "ShodhResearchAgent", "TarkCodeLogicAgent", "DrishtiCriticAgent"),
        )

    if any(k in low for k in ("send email", "email ", "calendar", "schedule ", "deploy", "merge pr", "book ", "webhook")):
        return RoutePlan(
            tier=ExecutionTier.WORKFLOW_HITL,
            reason="External or mutating personal workflow routed with mandatory HITL gate.",
            suggested_roles=("TituCoordinator", "KavachPolicyGuard", "PersonalOpsAgent"),
        )

    return RoutePlan(
        tier=ExecutionTier.FAST_SINGLE,
        reason="Lightweight personal request handled in a single fast pass.",
        suggested_roles=("TituCoordinator",),
    )
