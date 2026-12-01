"""Titu Parallel Actor Swarm & 4-Agent Council (Titu, Shodh, Tark, Drishti)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from typing import Any, Awaitable, Callable
import urllib.request

from ..kernel.events import EventBus
from ..kernel.policy import Vault, check_safety_policy, evaluate_action_risk
from ..kernel.router import ExecutionTier, route_complexity
from ..kernel.store import EventCheckpointStore, NodeRecord
from ..memory.smriti import SmritiMemory

ActorFn = Callable[[NodeRecord, dict[str, Any]], Awaitable[dict[str, Any]]]

PERSONA_PREFIXES: dict[str, str] = {
    "titu_witty": "Titu here, council synced — ",
    "executive": "Executive Brief — ",
    "focused": "Done — ",
}


def call_gemini_optional(prompt: str, api_key: str | None = None) -> str | None:
    """Optional zero-dependency Gemini 2.5 Flash synthesis; returns None offline or without key."""
    key = api_key or os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["candidates"][0]["content"]["parts"][0]["text"]
    except Exception:
        return None


def plan_titu_dag(goal: str, persona: str = "titu_witty") -> tuple[ExecutionTier, list[NodeRecord]]:
    """Plans a complexity-aware async DAG for Titu (FAST_SINGLE, WORKFLOW_HITL, or PARALLEL_COUNCIL)."""
    ok, reason = check_safety_policy(goal)
    if not ok:
        return ExecutionTier.FAST_SINGLE, [
            NodeRecord(
                node_id="kavach_block",
                agent_role="KavachPolicyGuard",
                action="reject_unsafe_goal",
                payload={"goal": goal, "reason": reason},
                status="BLOCKED",
                error=reason,
            )
        ]

    route = route_complexity(goal)
    wave1 = [
        NodeRecord(
            node_id="triage",
            agent_role="TituCoordinator",
            action="classify_and_plan",
            deps=[],
            payload={"goal": goal, "tier": route.tier.value, "targets": list(route.targets)},
        ),
        NodeRecord(
            node_id="kavach_check",
            agent_role="KavachPolicyGuard",
            action="verify_safety_policy",
            deps=[],
            payload={"goal": goal},
        ),
        NodeRecord(
            node_id="smriti_recall",
            agent_role="SmritiMemoryAgent",
            action="recall_and_capture",
            deps=[],
            payload={"goal": goal},
        ),
    ]

    if route.tier == ExecutionTier.FAST_SINGLE:
        return route.tier, [
            *wave1,
            NodeRecord(
                node_id="titu_reply",
                agent_role="TituVoiceAgent",
                action="compose_reply",
                deps=["triage", "kavach_check", "smriti_recall"],
                payload={"goal": goal, "persona": persona, "tier": route.tier.value},
            ),
        ]

    if route.tier == ExecutionTier.WORKFLOW_HITL:
        risk = evaluate_action_risk("send_email_or_book_calendar", goal)
        return route.tier, [
            *wave1,
            NodeRecord(
                node_id="personal_ops_draft",
                agent_role="PersonalOpsAgent",
                action="draft_external_action",
                deps=["triage", "smriti_recall"],
                payload={"goal": goal},
            ),
            NodeRecord(
                node_id="commit_action",
                agent_role="PersonalOpsAgent",
                action="send_email_or_book_calendar",
                deps=["kavach_check", "personal_ops_draft"],
                payload={"goal": goal, "risk_level": risk.risk_level},
                requires_hitl=True,
            ),
            NodeRecord(
                node_id="titu_reply",
                agent_role="TituVoiceAgent",
                action="compose_reply",
                deps=["commit_action"],
                payload={"goal": goal, "persona": persona, "tier": route.tier.value},
            ),
        ]

    # PARALLEL_COUNCIL: Grok 4.20-inspired 4-Agent Parallel Council (Shodh + Tark + Drishti + Titu)
    return route.tier, [
        *wave1,
        NodeRecord(
            node_id="shodh_research",
            agent_role="ShodhResearchAgent",
            action="gather_facts_and_benchmarks",
            deps=["triage", "smriti_recall"],
            payload={"goal": goal, "targets": list(route.targets)},
        ),
        NodeRecord(
            node_id="tark_logic",
            agent_role="TarkCodeLogicAgent",
            action="verify_logic_and_architecture",
            deps=["triage", "smriti_recall"],
            payload={"goal": goal},
        ),
        NodeRecord(
            node_id="synthesis",
            agent_role="TituCoordinator",
            action="merge_council_artifacts",
            deps=["kavach_check", "shodh_research", "tark_logic"],
            payload={"goal": goal},
        ),
        NodeRecord(
            node_id="drishti_critic",
            agent_role="DrishtiCriticAgent",
            action="blind_spot_and_consensus_audit",
            deps=["synthesis"],
            payload={"goal": goal},
        ),
        NodeRecord(
            node_id="titu_reply",
            agent_role="TituVoiceAgent",
            action="compose_reply",
            deps=["drishti_critic"],
            payload={"goal": goal, "persona": persona, "tier": route.tier.value},
        ),
    ]


class TituSwarmRuntime:
    """Async multi-agent actor runtime with dynamic spawning, critic revision, and crash recovery."""

    def __init__(
        self,
        store: EventCheckpointStore,
        *,
        bus: EventBus | None = None,
        vault: Vault | None = None,
        max_retries: int = 2,
        max_revisions: int = 1,
    ) -> None:
        self.store = store
        self.bus = bus or EventBus()
        self.vault = vault or Vault()
        self.memory = SmritiMemory(store.conn, vault=self.vault)
        self.max_retries = max_retries
        self.max_revisions = max_revisions
        self.actors: dict[str, ActorFn] = self._default_actors()

    def _default_actors(self) -> dict[str, ActorFn]:
        async def handle_triage(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            targets = node.payload.get("targets") or []
            spawn_nodes: list[dict[str, Any]] = []
            if len(targets) >= 2:
                for idx, target in enumerate(targets, start=1):
                    slug = re.sub(r"[^a-z0-9]+", "_", target.lower()).strip("_") or f"item_{idx}"
                    spawn_nodes.append(
                        {
                            "node_id": f"dyn_shodh_{slug}",
                            "agent_role": "ShodhResearchAgent",
                            "action": f"deep_dive_{slug}",
                            "deps": ["triage", "smriti_recall"],
                            "payload": {"target": target, "goal": node.payload.get("goal", "")},
                            "attach_to_downstream": "synthesis",
                        }
                    )
            return {"tier": node.payload.get("tier"), "targets": targets, "spawn_nodes": spawn_nodes}

        async def handle_kavach(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            ok, reason = check_safety_policy(node.payload.get("goal", ""))
            return {"policy_passed": ok, "reason": reason or "All Kavach safety checks passed"}

        async def handle_smriti(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            goal = node.payload.get("goal", "")
            captured = self.memory.auto_capture(goal)
            recalled = self.memory.recall(goal, limit=4)
            return {
                "recalled_count": len(recalled),
                "memories": recalled,
                "auto_captured": captured.title if captured else None,
            }

        async def handle_specialist(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            target = node.payload.get("target")
            return {
                "role": node.agent_role,
                "artifact": f"{node.agent_role} completed {node.action}" + (f" for '{target}'" if target else ""),
                "memory_items_used": bb.get("smriti_recall", {}).get("recalled_count", 0),
                "target": target,
            }

        async def handle_merge(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            dyn = sorted(k for k in bb if k.startswith("dyn_shodh_"))
            return {"plan_ready": True, "council_inputs": sorted(bb.keys()), "dynamic_workers": dyn}

        async def handle_critic(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            if not bb.get("kavach_check", {}).get("policy_passed", True):
                raise ValueError("Drishti rejected plan: Kavach policy check failed")
            return {
                "verdict": "PASS",
                "votes": {"Shodh": "APPROVE", "Tark": "APPROVE", "Drishti": "APPROVE"},
                "confidence": 0.97,
            }

        async def handle_revision(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            return {
                "revision_number": node.payload.get("revision_number", 1),
                "applied_feedback": node.payload.get("feedback", "Tightened constraints"),
                "status": "PATCHED",
            }

        async def handle_voice(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            persona = node.payload.get("persona", "titu_witty")
            goal = self.vault.scrub(node.payload.get("goal", ""))
            prefix = PERSONA_PREFIXES.get(persona, "Done — ")
            dyn = bb.get("synthesis", {}).get("dynamic_workers", [])
            mems = bb.get("smriti_recall", {}).get("memories", [])
            summary = (
                f"{prefix}handled '{goal}' via {node.payload.get('tier')} tier"
                + (f" ({len(dyn)} dynamic parallel sub-agents)" if dyn else "")
                + (f" with {len(mems)} Smriti memories." if mems else ".")
            )
            live = call_gemini_optional(f"Reply as Titu in '{persona}' tone in 2 concise sentences: {summary}")
            return {"persona": persona, "reply": live or summary, "live_gemini": bool(live)}

        return {
            "TituCoordinator": handle_triage,
            "KavachPolicyGuard": handle_kavach,
            "SmritiMemoryAgent": handle_smriti,
            "ShodhResearchAgent": handle_specialist,
            "TarkCodeLogicAgent": handle_specialist,
            "PersonalOpsAgent": handle_specialist,
            "DrishtiCriticAgent": handle_critic,
            "RevisionAgent": handle_revision,
            "TituVoiceAgent": handle_voice,
        }

    def start_run(self, goal: str, *, run_id: str | None = None, persona: str = "titu_witty") -> str:
        rid = run_id or hashlib.sha256(f"{goal}:{time.time()}".encode()).hexdigest()[:12]
        tier, nodes = plan_titu_dag(goal, persona=persona)
        self.store.create_run(rid, self.vault.scrub(goal), tier.value, nodes)
        if any(n.status == "BLOCKED" for n in nodes):
            self.store.append_event(rid, "POLICY_BLOCKED", "KavachPolicyGuard", {"goal": self.vault.scrub(goal)})
        return rid

    async def _emit(self, run_id: str, topic: str, sender: str, payload: dict[str, Any]) -> None:
        self.store.append_event(run_id, topic, sender, payload)
        await self.bus.publish(topic, sender, payload, run_id=run_id)

    async def _spawn_dynamic(self, run_id: str, parent: NodeRecord, specs: list[dict[str, Any]]) -> None:
        existing = self.store.load_nodes(run_id)
        for spec in specs:
            nid = spec["node_id"]
            if nid in existing:
                continue
            child = NodeRecord(
                node_id=nid,
                agent_role=spec["agent_role"],
                action=spec["action"],
                deps=list(spec.get("deps", [parent.node_id])),
                payload=dict(spec.get("payload", {})),
                spawned_by=parent.node_id,
            )
            self.store.save_node(run_id, child)
            await self._emit(run_id, "DYNAMIC_SPAWN", parent.agent_role, {"node_id": nid, "role": child.agent_role})
            ds_id = spec.get("attach_to_downstream")
            if ds_id and ds_id in existing:
                ds = existing[ds_id]
                if nid not in ds.deps:
                    ds.deps.append(nid)
                    self.store.save_node(run_id, ds)

    async def _spawn_revision(self, run_id: str, critic: NodeRecord, feedback: str) -> None:
        existing = self.store.load_nodes(run_id)
        rev_count = sum(1 for n in existing.values() if n.agent_role == "RevisionAgent")
        if rev_count >= self.max_revisions:
            return
        rev_num = rev_count + 1
        rev_id = f"revision_patch_{rev_num}"
        recheck_id = f"drishti_recheck_{rev_num}"
        self.store.save_node(
            run_id,
            NodeRecord(
                node_id=rev_id,
                agent_role="RevisionAgent",
                action="apply_critic_feedback",
                deps=[critic.node_id],
                payload={"revision_number": rev_num, "feedback": feedback},
                spawned_by=critic.node_id,
            ),
        )
        self.store.save_node(
            run_id,
            NodeRecord(
                node_id=recheck_id,
                agent_role="DrishtiCriticAgent",
                action="reverify_revised_plan",
                deps=[rev_id],
                payload={"revision_number": rev_num, "is_recheck": True},
                spawned_by=critic.node_id,
            ),
        )
        for ds in existing.values():
            if critic.node_id in ds.deps and ds.node_id not in (rev_id, recheck_id):
                ds.deps = [recheck_id if d == critic.node_id else d for d in ds.deps]
                self.store.save_node(run_id, ds)
        await self._emit(run_id, "COUNCIL_REVISE", critic.agent_role, {"revision": rev_num, "feedback": feedback})

    async def run(
        self,
        run_id: str,
        *,
        hitl_approved: bool = False,
        crash_after_node: str | None = None,
    ) -> dict[str, Any]:
        nodes = self.store.load_nodes(run_id)
        if any(n.status == "BLOCKED" for n in nodes.values()):
            return {"run_id": run_id, "status": "BLOCKED", "nodes": nodes, "blackboard": self.store.read_blackboard(run_id)}

        while True:
            nodes = self.store.load_nodes(run_id)
            if all(n.status == "COMPLETED" for n in nodes.values()):
                return {"run_id": run_id, "status": "COMPLETED", "nodes": nodes, "blackboard": self.store.read_blackboard(run_id)}
            if any(n.status == "FAILED" for n in nodes.values()):
                return {"run_id": run_id, "status": "FAILED", "nodes": nodes, "blackboard": self.store.read_blackboard(run_id)}

            done_ids = {nid for nid, n in nodes.items() if n.status == "COMPLETED"}
            ready = [n for n in nodes.values() if n.status in ("PENDING", "AWAITING_HITL") and all(d in done_ids for d in n.deps)]
            if not ready:
                break

            hitl_waiting = [n for n in ready if n.requires_hitl and not hitl_approved]
            if hitl_waiting and len(hitl_waiting) == len(ready):
                for hn in hitl_waiting:
                    hn.status = "AWAITING_HITL"
                    self.store.save_node(run_id, hn)
                    await self._emit(run_id, "HITL_GATE", hn.agent_role, {"node_id": hn.node_id, "action": hn.action})
                return {"run_id": run_id, "status": "AWAITING_HITL", "nodes": self.store.load_nodes(run_id), "blackboard": self.store.read_blackboard(run_id)}

            batch = [n for n in ready if not (n.requires_hitl and not hitl_approved)]
            if not batch:
                continue

            async def exec_node(n: NodeRecord) -> None:
                # TituCoordinator handles both triage and synthesis merge
                if n.node_id == "synthesis" and n.agent_role == "TituCoordinator":
                    fn = self._merge_actor
                else:
                    fn = self.actors[n.agent_role]
                while n.attempts <= self.max_retries:
                    n.attempts += 1
                    n.status = "RUNNING"
                    self.store.save_node(run_id, n)
                    try:
                        bb = self.store.read_blackboard(run_id)
                        result = await fn(n, bb)
                        n.output = result
                        n.status = "COMPLETED"
                        n.error = None
                        self.store.save_node(run_id, n)
                        self.store.write_blackboard(run_id, n.node_id, result, n.agent_role)
                        await self._emit(run_id, "NODE_COMPLETED", n.agent_role, {"node_id": n.node_id})

                        if isinstance(result, dict) and result.get("spawn_nodes"):
                            await self._spawn_dynamic(run_id, n, result["spawn_nodes"])
                        if isinstance(result, dict) and result.get("verdict") == "REVISE":
                            await self._spawn_revision(run_id, n, str(result.get("feedback", "Needs revision")))
                        return
                    except Exception as exc:
                        n.error = str(exc)
                        if n.attempts > self.max_retries:
                            n.status = "FAILED"
                            self.store.save_node(run_id, n)
                            await self._emit(run_id, "NODE_FAILED", n.agent_role, {"node_id": n.node_id, "error": n.error})
                            return
                        await asyncio.sleep(0.01)

            await asyncio.gather(*(exec_node(n) for n in batch))
            if crash_after_node and any(n.node_id == crash_after_node and n.status == "COMPLETED" for n in batch):
                raise RuntimeError(f"Simulated crash right after node '{crash_after_node}'")

        return {"run_id": run_id, "status": "COMPLETED", "nodes": self.store.load_nodes(run_id), "blackboard": self.store.read_blackboard(run_id)}

    async def _merge_actor(self, node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0.005)
        dyn = sorted(k for k in bb if k.startswith("dyn_shodh_"))
        return {"plan_ready": True, "council_inputs": sorted(bb.keys()), "dynamic_workers": dyn}
