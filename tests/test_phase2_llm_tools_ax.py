"""Phase 2 verification suite: MultiProviderLLM failover, Real Tools, MCP Bridge & Agentic UX."""

import asyncio
from pathlib import Path
import tempfile
import unittest

from titu.agents import TituSwarmRuntime
from titu.kernel import (
    CircuitBreaker,
    EventCheckpointStore,
    MultiProviderLLM,
    ProviderError,
    ProviderSpec,
)
from titu.tools import (
    MCPClientBridge,
    ToolRegistry,
    ToolSpec,
    register_web_tools,
    register_workspace_tools,
)


class TituPhase2LLMToolsAXTests(unittest.TestCase):
    def test_multi_provider_llm_failover_and_circuit_breaker(self):
        calls: list[str] = []

        def flaky_transport(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> str:
            calls.append(spec.name)
            if spec.name == "primary-gemini":
                raise ProviderError("HTTP 429 rate limit", retryable=True)
            return f"Answer from {spec.name}"

        breaker = CircuitBreaker(threshold=2, cooldown_sec=60.0, clock=lambda: 1000.0)
        llm = MultiProviderLLM(
            [
                ProviderSpec(name="primary-gemini", kind="gemini", model="gemini-2.5-flash"),
                ProviderSpec(name="backup-ollama", kind="ollama", model="gemma4:e4b"),
            ],
            transport=flaky_transport,
            breaker=breaker,
        )

        # First 2 calls hit primary (fails -> trips breaker) and fail over to backup
        r1 = asyncio.run(llm.complete("sys", "q1"))
        r2 = asyncio.run(llm.complete("sys", "q2"))
        # 3rd call skips open primary circuit and goes straight to backup
        r3 = asyncio.run(llm.complete("sys", "q3"))

        self.assertEqual(r1.provider, "backup-ollama")
        self.assertEqual(r2.provider, "backup-ollama")
        self.assertEqual(r3.provider, "backup-ollama")
        self.assertTrue(breaker.is_open("primary-gemini"))
        self.assertEqual(calls, ["primary-gemini", "backup-ollama", "primary-gemini", "backup-ollama", "backup-ollama"])

    def test_council_actors_use_live_llm_engine(self):
        def fake_transport(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> str:
            if "Shodh" in system_prompt:
                return "Shodh live benchmark: FastAPI vs Go Fiber"
            if "Tark" in system_prompt:
                return "Tark live logic check: async I/O verified"
            if "Drishti" in system_prompt:
                return "Drishti live audit: zero regressions"
            return "Titu live synthesis complete"

        llm = MultiProviderLLM(
            [ProviderSpec(name="gemini-flash", kind="gemini", model="gemini-2.5-flash")],
            transport=fake_transport,
        )
        store = EventCheckpointStore(":memory:")
        rt = TituSwarmRuntime(store, llm=llm)
        rid = rt.start_run("Compare FastAPI and Go Fiber for APIs", run_id="live-council")
        res = asyncio.run(rt.run(rid))

        self.assertEqual(res["status"], "COMPLETED")
        self.assertTrue(res["blackboard"]["shodh_research"]["live_llm"])
        self.assertTrue(res["blackboard"]["tark_logic"]["live_llm"])
        self.assertTrue(res["blackboard"]["drishti_critic"]["live_llm"])
        self.assertEqual(res["blackboard"]["titu_reply"]["reply"], "Titu live synthesis complete")

    def test_parallel_tool_registry_allowlist_hitl_and_vault_scrubbing(self):
        reg = ToolRegistry()
        reg.register(
            ToolSpec(
                name="read_secret",
                description="Returns text containing an API key",
                handler=lambda args: {"snippet": "token=AIzaSySecretKey12345678901234567890"},
                risk_level="LOW",
                allowed_roles=("ShodhResearchAgent",),
            )
        )
        reg.register(
            ToolSpec(
                name="send_email",
                description="Send an email",
                handler=lambda args: {"sent": True},
                risk_level="HIGH",
            )
        )

        # Role enforcement
        denied = asyncio.run(reg.execute("read_secret", {}, agent_role="TarkCodeLogicAgent"))
        self.assertFalse(denied.ok)
        self.assertIn("not permitted", denied.error or "")

        # Vault scrubbing on output
        ok_read = asyncio.run(reg.execute("read_secret", {}, agent_role="ShodhResearchAgent"))
        self.assertTrue(ok_read.ok)
        self.assertIn("[REDACTED_GEMINI_KEY]", ok_read.output["snippet"])

        # HITL enforcement on HIGH risk tool
        paused = asyncio.run(reg.execute("send_email", {"to": "a@b.com"}, hitl_approved=False))
        self.assertFalse(paused.ok)
        self.assertTrue(paused.requires_hitl)

        approved = asyncio.run(reg.execute("send_email", {"to": "a@b.com"}, hitl_approved=True))
        self.assertTrue(approved.ok)
        self.assertTrue(approved.output["sent"])

    def test_workspace_tools_block_path_traversal_and_web_blocks_ssrf(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = ToolRegistry()
            register_workspace_tools(reg, Path(tmp))
            register_web_tools(reg)

            w = asyncio.run(reg.execute("workspace_write_file", {"path": "notes/todo.txt", "content": "Ship Titu"}, agent_role="TarkCodeLogicAgent"))
            self.assertTrue(w.ok)
            r = asyncio.run(reg.execute("workspace_read_file", {"path": "notes/todo.txt"}))
            self.assertEqual(r.output["content"], "Ship Titu")

            escape = asyncio.run(reg.execute("workspace_read_file", {"path": "../../etc/passwd"}))
            self.assertFalse(escape.ok)
            self.assertIn("Path traversal blocked", escape.error or "")

            ssrf = asyncio.run(reg.execute("web_fetch", {"url": "http://127.0.0.1:8080/admin"}))
            self.assertFalse(ssrf.ok)
            self.assertIn("Blocked private or loopback host", ssrf.error or "")

    def test_mcp_client_bridge_mounts_tools_with_kavach_risk(self):
        def fake_mcp_server(req: dict) -> dict:
            if req["method"] == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req["id"],
                    "result": {
                        "tools": [
                            {"name": "list_events", "description": "List calendar events"},
                            {"name": "create_event", "description": "Create calendar event"},
                        ]
                    },
                }
            if req["method"] == "tools/call":
                return {"jsonrpc": "2.0", "id": req["id"], "result": {"called": req["params"]["name"]}}
            return {"jsonrpc": "2.0", "id": req["id"], "error": "unknown method"}

        reg = ToolRegistry()
        bridge = MCPClientBridge("gcal", fake_mcp_server)
        mounted = asyncio.run(bridge.mount_into_registry(reg))
        self.assertEqual(mounted, ["mcp_gcal_list_events", "mcp_gcal_create_event"])

        # Read-only MCP tool runs immediately
        r_list = asyncio.run(reg.execute("mcp_gcal_list_events", {}))
        self.assertTrue(r_list.ok)
        self.assertEqual(r_list.output["called"], "list_events")

        # Mutating MCP tool pauses for HITL unless approved
        r_create_blocked = asyncio.run(reg.execute("mcp_gcal_create_event", {"title": "Sync"}, hitl_approved=False))
        self.assertTrue(r_create_blocked.requires_hitl)
        r_create_ok = asyncio.run(reg.execute("mcp_gcal_create_event", {"title": "Sync"}, hitl_approved=True))
        self.assertTrue(r_create_ok.ok)

    def test_agentic_ux_narration_action_cards_steering_and_memory_forget(self):
        store = EventCheckpointStore(":memory:")
        rt = TituSwarmRuntime(store)

        # 1. Structured ActionCard + Live Narration on HITL run
        rid = rt.start_run("Send email to Alex about demo", run_id="ax-hitl")
        res = asyncio.run(rt.run(rid, hitl_approved=False))
        self.assertEqual(res["status"], "AWAITING_HITL")
        self.assertEqual(len(res["action_cards"]), 1)
        self.assertEqual(res["action_cards"][0]["options"], ["approve", "edit", "reject"])
        events = store.list_events(rid)
        self.assertTrue(any(e["topic"] == "NARRATION" for e in events))

        # 2. Mid-flight steering before approval is incorporated into final reply
        asyncio.run(rt.steer(rid, "Keep the email under 3 sentences"))
        res_done = asyncio.run(rt.run(rid, hitl_approved=True))
        self.assertEqual(res_done["status"], "COMPLETED")
        self.assertIn("Keep the email under 3 sentences", res_done["blackboard"]["titu_reply"]["reply"])

        # 3. Transparent Smriti memory save + forget
        r_save = rt.start_run("Remember that my favorite framework is FastAPI", run_id="ax-mem-save")
        asyncio.run(rt.run(r_save))
        self.assertTrue(any(e["topic"] == "MEMORY_SAVED" for e in store.list_events(r_save)))

        r_forget = rt.start_run("Forget my favorite framework FastAPI", run_id="ax-mem-forget")
        asyncio.run(rt.run(r_forget))
        self.assertTrue(any(e["topic"] == "MEMORY_FORGOTTEN" for e in store.list_events(r_forget)))
        self.assertEqual(rt.memory.list_all(), [])


if __name__ == "__main__":
    unittest.main()
