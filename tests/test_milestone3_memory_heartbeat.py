"""Milestone 3 & 4 verification suite: Smriti Personal Memory, HeartbeatDaemon & CLI."""

import asyncio
import subprocess
import sys
import unittest

from titu.agents import TituSwarmRuntime
from titu.daemon import HeartbeatDaemon
from titu.kernel import EventCheckpointStore


class TituMilestone3MemoryHeartbeatTests(unittest.TestCase):
    def test_smriti_vault_scrubs_secrets_before_persisting(self):
        store = EventCheckpointStore(":memory:")
        rt = TituSwarmRuntime(store)
        rec = rt.memory.upsert("profile", "API Note", "My key is AIzaSySecret12345678901234567890", pinned=True)
        self.assertNotIn("AIzaSySecret", rec.content)
        self.assertIn("[REDACTED_GEMINI_KEY]", rec.content)

    def test_smriti_auto_captures_and_recalls_across_runs(self):
        store = EventCheckpointStore(":memory:")
        rt = TituSwarmRuntime(store)
        r1 = rt.start_run("Remember that I prefer compact h-9 rounded-lg UI controls", run_id="mem-1")
        asyncio.run(rt.run(r1))

        r2 = rt.start_run("Build a new settings screen UI", run_id="mem-2")
        res2 = asyncio.run(rt.run(r2))
        self.assertEqual(res2["status"], "COMPLETED")
        mems = res2["blackboard"]["smriti_recall"]["memories"]
        self.assertTrue(any("rounded-lg" in m["content"] for m in mems))

    def test_heartbeat_daemon_triggers_due_watchers_and_respects_interval(self):
        store = EventCheckpointStore(":memory:")
        rt = TituSwarmRuntime(store)
        hb = HeartbeatDaemon(store.conn)

        hb.register("morning_brief", "Morning Briefing", "Send email summary of today's tasks", interval_seconds=3600)
        hb.register("paused_job", "Paused Watcher", "Check CI", interval_seconds=60, enabled=False)

        async def trigger(job):
            rid = rt.start_run(job.goal_template)
            return await rt.run(rid, hitl_approved=False)

        fired1 = asyncio.run(hb.tick(trigger, now=1000.0))
        self.assertEqual(len(fired1), 1)
        self.assertEqual(fired1[0]["job_id"], "morning_brief")
        self.assertEqual(fired1[0]["status"], "AWAITING_HITL")

        fired2 = asyncio.run(hb.tick(trigger, now=2000.0))
        self.assertEqual(fired2, [])

        fired3 = asyncio.run(hb.tick(trigger, now=5000.0))
        self.assertEqual(len(fired3), 1)

    def test_cli_smoke_json_output(self):
        proc = subprocess.run(
            [sys.executable, "-m", "titu.channels.cli", "Compare Redis and SQLite for local caching", "--db", ":memory:", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn('"status": "COMPLETED"', proc.stdout)
        self.assertIn("Titu here, council synced", proc.stdout)


if __name__ == "__main__":
    unittest.main()
