"""Authenticated local App Server for Titu (HTTP + SSE event stream + Steering)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from typing import Any

from ..agents.council import TituSwarmRuntime
from ..daemon.heartbeat import HeartbeatDaemon
from ..kernel.store import EventCheckpointStore

DB_PATH = os.environ.get("TITU_DB", "titu.db")
TOKEN = os.environ.get("TITU_TOKEN") or secrets.token_urlsafe(24)
STORE = EventCheckpointStore(DB_PATH)
RUNTIME = TituSwarmRuntime(STORE)
HEARTBEAT = HeartbeatDaemon(STORE.conn)


def _serialize(res: dict[str, Any]) -> dict[str, Any]:
    rid = res["run_id"]
    payload: dict[str, Any] = {
        "run_id": rid,
        "status": res["status"],
        "nodes": {nid: asdict(n) for nid, n in res["nodes"].items()},
        "blackboard": res["blackboard"],
        "events": STORE.list_events(rid),
    }
    if "action_cards" in res:
        payload["action_cards"] = res["action_cards"]
    return payload


class TituAppServerHandler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        pass

    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization", "").encode("utf-8")
        expected = f"Bearer {TOKEN}".encode("utf-8")
        if self.headers.get("Origin") or not hmac.compare_digest(auth, expected):
            self._send_json(401, {"error": "Authentication required (Bearer TITU_TOKEN)."})
            return False
        return True

    def _send_json(self, code: int, payload: Any) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "service": "titu"})
            return
        if not self._authorized():
            return
        if self.path == "/memories":
            self._send_json(200, [asdict(m) for m in RUNTIME.memory.list_all()])
        elif self.path == "/watchers":
            self._send_json(200, [asdict(w) for w in HEARTBEAT.list_jobs()])
        elif self.path == "/tools":
            self._send_json(200, RUNTIME.tools.list_tools())
        elif self.path.startswith("/events/"):
            rid = self.path.split("/events/", 1)[1].strip("/")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            for ev in STORE.list_events(rid):
                chunk = f"id: {ev['seq']}\nevent: {ev['topic']}\ndata: {json.dumps(ev)}\n\n"
                self.wfile.write(chunk.encode("utf-8"))
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        if self.path == "/runs":
            rid = RUNTIME.start_run(body.get("goal", ""), persona=body.get("persona", "titu_witty"))
            res = asyncio.run(RUNTIME.run(rid, hitl_approved=bool(body.get("hitl_approved", False))))
            self._send_json(200, _serialize(res))
        elif self.path == "/runs/approve":
            res = asyncio.run(RUNTIME.run(body["run_id"], hitl_approved=True))
            self._send_json(200, _serialize(res))
        elif self.path == "/runs/steer":
            sig = asyncio.run(
                RUNTIME.steer(body["run_id"], body.get("instruction", ""), cancel=bool(body.get("cancel", False)))
            )
            self._send_json(200, asdict(sig))
        elif self.path == "/memories":
            rec = RUNTIME.memory.upsert(
                category=body.get("category", "preference"),
                title=body["title"],
                content=body["content"],
                tags=body.get("tags", []),
                pinned=bool(body.get("pinned", False)),
            )
            self._send_json(200, asdict(rec))
        elif self.path == "/heartbeat/tick":
            async def _fire(job):
                rid = RUNTIME.start_run(job.goal_template)
                return await RUNTIME.run(rid, hitl_approved=False)

            fired = asyncio.run(HEARTBEAT.tick(_fire))
            self._send_json(200, {"fired": fired})
        else:
            self._send_json(404, {"error": "Not found"})


def main() -> None:
    port = int(os.environ.get("TITU_PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), TituAppServerHandler)
    print(f"Titu App Server listening on http://127.0.0.1:{port} (Bearer token configured)")
    server.serve_forever()


if __name__ == "__main__":
    main()
