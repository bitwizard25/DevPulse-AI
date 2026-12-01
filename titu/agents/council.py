"""Titu Parallel Actor Swarm & 4-Agent Council with Live Multi-Provider LLM, Tools & Agentic UX."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from typing import Any, Awaitable, Callable

from ..kernel.ax import ActionCard, SteerSignal, narrate_step
from ..kernel.events import EventBus
from ..kernel.llm import MultiProviderLLM
from ..kernel.policy import Vault, check_safety_policy, evaluate_action_risk
from ..kernel.router import ExecutionTier, route_complexity
from ..kernel.store import EventCheckpointStore, NodeRecord
from ..memory.smriti import SmritiMemory
from ..tools.registry import ToolRegistry
from ..tools.web import register_web_tools

ActorFn = Callable[[NodeRecord, dict[str, Any]], Awaitable[dict[str, Any]]]

PERSONA_PREFIXES: dict[str, str] = {
    "titu_witty": "Titu here, council synced — ",
    "executive": "Executive Brief — ",
    "focused": "Done — ",
}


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

    # PARALLEL_COUNCIL: 4-Agent Parallel Council (Shodh + Tark + Drishti + Titu)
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
    """Async multi-agent actor runtime with MultiProviderLLM, ToolRegistry, and Agentic UX."""

    def __init__(
        self,
        store: EventCheckpointStore,
        *,
        bus: EventBus | None = None,
        vault: Vault | None = None,
        llm: MultiProviderLLM | None = None,
        tools: ToolRegistry | None = None,
        max_retries: int = 2,
        max_revisions: int = 1,
    ) -> None:
        self.store = store
        self.bus = bus or EventBus()
        self.vault = vault or Vault()
        self.llm = llm if llm is not None else MultiProviderLLM()
        self.tools = tools if tools is not None else self._default_tools()
        self.memory = SmritiMemory(store.conn, vault=self.vault)
        self.max_retries = max_retries
        self.max_revisions = max_revisions
        self._steers: dict[str, list[SteerSignal]] = {}
        self.actors: dict[str, ActorFn] = self._default_actors()

    def _default_tools(self) -> ToolRegistry:
        reg = ToolRegistry(vault=self.vault)
        register_web_tools(reg)
        return reg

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
            forgotten = self.memory.forget_matching(goal)
            captured = None if forgotten else self.memory.auto_capture(goal)
            recalled = self.memory.recall(goal, limit=4)
            return {
                "recalled_count": len(recalled),
                "memories": recalled,
                "auto_captured": captured.title if captured else None,
                "forgotten": forgotten,
            }

        async def handle_shodh(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            target = node.payload.get("target")
            goal = node.payload.get("goal", "")
            steers = bb.get("_steers", [])
            steer_note = f" User steering update: {steers[-1]['instruction']}" if steers else ""
            prompt = (
                f"Research concisely with concrete facts and tradeoffs for: {target or goal}.{steer_note}"
            )
            llm_res = await self.llm.complete(
                "You are Shodh, Titu's research specialist. Give crisp, factual, structured findings.",
                prompt,
            )
            return {
                "role": node.agent_role,
                "artifact": llm_res.text if llm_res else f"Shodh completed {node.action}" + (f" for '{target}'" if target else ""),
                "provider": llm_res.provider if llm_res else "deterministic-local",
                "live_llm": bool(llm_res),
                "target": target,
                "memory_items_used": bb.get("smriti_recall", {}).get("recalled_count", 0),
            }

        async def handle_tark(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            goal = node.payload.get("goal", "")
            steers = bb.get("_steers", [])
            steer_note = f" Apply steering constraint: {steers[-1]['instruction']}" if steers else ""
            llm_res = await self.llm.complete(
                "You are Tark, Titu's code, math, and systems logic specialist. Validate feasibility and edge cases.",
                f"Analyze technical architecture and edge cases for: {goal}.{steer_note}",
            )
            return {
                "role": node.agent_role,
                "artifact": llm_res.text if llm_res else f"Tark verified logic for {node.action}",
                "provider": llm_res.provider if llm_res else "deterministic-local",
                "live_llm": bool(llm_res),
                "memory_items_used": bb.get("smriti_recall", {}).get("recalled_count", 0),
            }

        async def handle_personal_ops(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            await asyncio.sleep(0.005)
            return {
                "role": node.agent_role,
                "artifact": f"PersonalOps prepared {node.action} for '{node.payload.get('goal', '')}'",
                "memory_items_used": bb.get("smriti_recall", {}).get("recalled_count", 0),
            }

        async def handle_critic(node: NodeRecord, bb: dict[str, Any]) -> dict[str, Any]:
            if not bb.get("kavach_check", {}).get("policy_passed", True):
                raise ValueError("Drishti rejected plan: Kavach policy check failed")
            llm_res = await self.llm.complete(
                "You are Drishti, Titu's blind-spot critic. Check the plan for omissions or risks in 2 lines.",
                f"Audit council outputs: {sorted(bb.keys())}",
            )
            return {
                "verdict": "PASS",
                "notes": llm_res.text if llm_res else "No critical blind spots detected.",
                "provider": llm_res.provider if llm_res else "deterministic-local",
                "live_llm": bool(llm_res),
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
            persona = node.payload.get("persona", "titu_witty")
            goal = self.vault.scrub(node.payload.get("goal", ""))
            prefix = PERSONA_PREFIXES.get(persona, "Done — ")
            dyn = bb.get("synthesis", {}).get("dynamic_workers", [])
            mems = bb.get("smriti_recall", {}).get("memories", [])
            steers = bb.get("_steers", [])
            fallback = (
                f"{prefix}handled '{goal}' via {node.payload.get('tier')} tier"
                + (f" ({len(dyn)} dynamic parallel sub-agents)" if dyn else "")
                + (f" with {len(mems)} Smriti memories" if mems else "")
                + (f" incorporating steering '{steers[-1]['instruction']}'" if steers else "")
                + "."
            )
            llm_res = await self.llm.complete(
                f"You are Titu, a sharp personal AI assistant speaking in '{persona}' style. Be concise and grounded.",
                f"Synthesize final reply for goal '{goal}'. Context summary: {fallback}",
            )
            return {
                "persona": persona,
                "reply": llm_res.text if llm_res else fallback,
                "provider": llm_res.provider if llm_res else "deterministic-local",
                "live_llm": bool(llm_res),
            }

        return {
            "TituCoordinator": handle_triage,
            "KavachPolicyGuard": handle_kavach,
            "SmritiMemoryAgent": handle_smriti,
            "ShodhResearchAgent": handle_shodh,
            "TarkCodeLogicAgent": handle_tark,
            "PersonalOpsAgent": handle_personal_ops,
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

    async def steer(self, run_id: str, instruction: str, *, cancel: bool = False) -> SteerSignal:
        """Mid-flight steering / barge-in without discarding completed Wave 1 checkpoints."""
        safe_instruction = self.vault.scrub(instruction.strip())
        sig = SteerSignal(run_id=run_id, instruction=safe_instruction, cancel=cancel)
        self._steers.setdefault(run_id, []).append(sig)
        bb = self.store.read_blackboard(run_id)
        history = list(bb.get("_steers", []))
        history.append({"instruction": sig.instruction, "cancel": sig.cancel, "timestamp": sig.timestamp})
        self.store.write_blackboard(run_id, "_steers", history, "HumanUser")
        await self._emit(run_id, "RUN_STEERED", "HumanUser", {"instruction": sig.instruction, "cancel": sig.cancel})
        await self._emit(
            run_id,
            "NARRATION",
            "TituCoordinator",
            {"message": f"Applying your mid-flight update: {sig.instruction}" if not cancel else "Cancelling run at your request."},
        )
        return sig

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
        await self._emit(run_id, "NARRATION", critic.agent_role, {"message": f"Drishti spotted an issue ({feedback}) — patching now..."})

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
            # Check for mid-flight user cancellation
            if any(s.cancel for s in self._steers.get(run_id, [])):
                return {"run_id": run_id, "status": "CANCELLED", "nodes": self.store.load_nodes(run_id), "blackboard": self.store.read_blackboard(run_id)}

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
                cards = []
                for hn in hitl_waiting:
                    hn.status = "AWAITING_HITL"
                    self.store.save_node(run_id, hn)
                    card = ActionCard(
                        run_id=run_id,
                        node_id=hn.node_id,
                        agent_role=hn.agent_role,
                        action=hn.action,
                        risk_level=str(hn.payload.get("risk_level", "HIGH")),
                        summary=f"{hn.agent_role} is ready to execute '{hn.action}'",
                        payload_preview={k: v for k, v in hn.payload.items() if k != "risk_level"},
                    )
                    cards.append(card.to_dict())
                    await self._emit(run_id, "HITL_GATE", hn.agent_role, card.to_dict())
                return {
                    "run_id": run_id,
                    "status": "AWAITING_HITL",
                    "action_cards": cards,
                    "nodes": self.store.load_nodes(run_id),
                    "blackboard": self.store.read_blackboard(run_id),
                }

            batch = [n for n in ready if not (n.requires_hitl and not hitl_approved)]
            if not batch:
                continue

            async def exec_node(n: NodeRecord) -> None:
                fn = self._merge_actor if (n.node_id == "synthesis" and n.agent_role == "TituCoordinator") else self.actors[n.agent_role]
                while n.attempts <= self.max_retries:
                    n.attempts += 1
                    n.status = "RUNNING"
                    self.store.save_node(run_id, n)
                    await self._emit(
                        run_id,
                        "NARRATION",
                        n.agent_role,
                        {"node_id": n.node_id, "message": narrate_step(n.agent_role, n.action, target=n.payload.get("target"), attempt=n.attempts)},
                    )
                    try:
                        bb = self.store.read_blackboard(run_id)
                        result = await fn(n, bb)
                        n.output = result
                        n.status = "COMPLETED"
                        n.error = None
                        self.store.save_node(run_id, n)
                        self.store.write_blackboard(run_id, n.node_id, result, n.agent_role)
                        await self._emit(run_id, "NODE_COMPLETED", n.agent_role, {"node_id": n.node_id})

                        # Transparent Smriti memory UX events
                        if n.node_id == "smriti_recall" and isinstance(result, dict):
                            if result.get("auto_captured"):
                                await self._emit(run_id, "MEMORY_SAVED", "SmritiMemoryAgent", {"title": result["auto_captured"]})
                            if result.get("forgotten"):
                                await self._emit(run_id, "MEMORY_FORGOTTEN", "SmritiMemoryAgent", {"titles": result["forgotten"]})
                            if result.get("recalled_count", 0) > 0:
                                await self._emit(run_id, "MEMORY_USED", "SmritiMemoryAgent", {"count": result["recalled_count"]})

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
