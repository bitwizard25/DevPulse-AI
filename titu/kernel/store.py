"""SQLite WAL event-sourced checkpoint and versioned blackboard store."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import sqlite3
import time
from typing import Any


@dataclass
class NodeRecord:
    node_id: str
    agent_role: str
    action: str
    deps: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    requires_hitl: bool = False
    status: str = "PENDING"
    output: dict[str, Any] | None = None
    error: str | None = None
    attempts: int = 0
    spawned_by: str | None = None


class EventCheckpointStore:
    """Durable SQLite (WAL) store for runs, event logs, DAG nodes, and versioned blackboard."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                tier TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS nodes (
                run_id TEXT NOT NULL,
                node_id TEXT NOT NULL,
                agent_role TEXT NOT NULL,
                action TEXT NOT NULL,
                deps_json TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                requires_hitl INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                output_json TEXT,
                error TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                spawned_by TEXT,
                PRIMARY KEY (run_id, node_id)
            );
            CREATE TABLE IF NOT EXISTS blackboard (
                run_id TEXT NOT NULL,
                key TEXT NOT NULL,
                value_json TEXT NOT NULL,
                author TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL,
                PRIMARY KEY (run_id, key)
            );
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                sender TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                timestamp REAL NOT NULL
            );
            """
        )
        self.conn.commit()

    def create_run(self, run_id: str, goal: str, tier: str, nodes: list[NodeRecord]) -> None:
        now = time.time()
        self.conn.execute(
            "INSERT OR REPLACE INTO runs (run_id, goal, tier, status, created_at, updated_at) VALUES (?, ?, ?, 'RUNNING', ?, ?)",
            (run_id, goal, tier, now, now),
        )
        for n in nodes:
            self.save_node(run_id, n, commit=False)
        self.conn.commit()

    def save_node(self, run_id: str, node: NodeRecord, commit: bool = True) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO nodes
            (run_id, node_id, agent_role, action, deps_json, payload_json, requires_hitl, status, output_json, error, attempts, spawned_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                node.node_id,
                node.agent_role,
                node.action,
                json.dumps(node.deps),
                json.dumps(node.payload),
                1 if node.requires_hitl else 0,
                node.status,
                json.dumps(node.output) if node.output is not None else None,
                node.error,
                node.attempts,
                node.spawned_by,
            ),
        )
        if commit:
            self.conn.commit()

    def load_nodes(self, run_id: str) -> dict[str, NodeRecord]:
        rows = self.conn.execute("SELECT * FROM nodes WHERE run_id = ?", (run_id,)).fetchall()
        return {
            r["node_id"]: NodeRecord(
                node_id=r["node_id"],
                agent_role=r["agent_role"],
                action=r["action"],
                deps=json.loads(r["deps_json"]),
                payload=json.loads(r["payload_json"]),
                requires_hitl=bool(r["requires_hitl"]),
                status=r["status"],
                output=json.loads(r["output_json"]) if r["output_json"] else None,
                error=r["error"],
                attempts=int(r["attempts"]),
                spawned_by=r["spawned_by"],
            )
            for r in rows
        }

    def write_blackboard(self, run_id: str, key: str, value: Any, author: str) -> int:
        row = self.conn.execute("SELECT version FROM blackboard WHERE run_id = ? AND key = ?", (run_id, key)).fetchone()
        next_ver = (int(row["version"]) + 1) if row else 1
        self.conn.execute(
            "INSERT OR REPLACE INTO blackboard (run_id, key, value_json, author, version, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, key, json.dumps(value), author, next_ver, time.time()),
        )
        self.conn.commit()
        return next_ver

    def read_blackboard(self, run_id: str) -> dict[str, Any]:
        rows = self.conn.execute("SELECT key, value_json FROM blackboard WHERE run_id = ?", (run_id,)).fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def append_event(self, run_id: str, topic: str, sender: str, payload: dict[str, Any]) -> int:
        cur = self.conn.execute(
            "INSERT INTO events (run_id, topic, sender, payload_json, timestamp) VALUES (?, ?, ?, ?, ?)",
            (run_id, topic, sender, json.dumps(payload), time.time()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_events(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM events WHERE run_id = ? ORDER BY seq ASC", (run_id,)).fetchall()
        return [
            {
                "seq": int(r["seq"]),
                "run_id": r["run_id"],
                "topic": r["topic"],
                "sender": r["sender"],
                "payload": json.loads(r["payload_json"]),
                "timestamp": float(r["timestamp"]),
            }
            for r in rows
        ]
