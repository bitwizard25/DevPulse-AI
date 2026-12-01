"""Titu CLI channel entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import os

from ..agents.council import TituSwarmRuntime
from ..kernel.store import EventCheckpointStore


def main() -> None:
    parser = argparse.ArgumentParser(prog="titu", description="Titu — Multi-agentic personal AI assistant")
    parser.add_argument("goal", help="Natural language task, question, or 'Remember that ...' instruction")
    parser.add_argument("--persona", default="titu_witty", choices=["titu_witty", "focused", "executive"])
    parser.add_argument("--db", default=os.environ.get("TITU_DB", "titu.db"))
    parser.add_argument("--approve", action="store_true", help="Pre-approve external HITL actions")
    parser.add_argument("--json", action="store_true", help="Output structured JSON trace")
    args = parser.parse_args()

    store = EventCheckpointStore(args.db)
    runtime = TituSwarmRuntime(store)
    rid = runtime.start_run(args.goal, persona=args.persona)
    res = asyncio.run(runtime.run(rid, hitl_approved=args.approve))

    if args.json:
        print(json.dumps({"run_id": rid, "status": res["status"], "blackboard": res["blackboard"]}, indent=2))
        return

    reply = res["blackboard"].get("titu_reply", {}).get("reply")
    if res["status"] == "AWAITING_HITL":
        print(f"[AWAITING_HITL] Run {rid} paused before external action. Re-run with --approve or approve via App Server.")
    elif res["status"] == "BLOCKED":
        print(f"[BLOCKED] {res['nodes']['kavach_block'].error}")
    else:
        print(reply or f"[{res['status']}] Run {rid} finished.")


if __name__ == "__main__":
    main()
