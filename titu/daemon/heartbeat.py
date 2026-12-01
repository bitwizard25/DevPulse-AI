"""Proactive Heartbeat Daemon for autonomous recurring personal and DevOps watchers."""

from __future__ import annotations

from dataclasses import dataclass
import sqlite3
import time
from typing import Any, Awaitable, Callable


@dataclass
class WatcherJob:
    job_id: str
    name: str
    goal_template: str
    interval_seconds: int
    enabled: bool = True
    last_run_at: float = 0.0
    last_run_id: str | None = None
    last_status: str = "IDLE"


class HeartbeatDaemon:
    """Evaluates due watchers and triggers autonomous Titu runs."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS titu_watchers (
                job_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                goal_template TEXT NOT NULL,
                interval_seconds INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at REAL NOT NULL DEFAULT 0,
                last_run_id TEXT,
                last_status TEXT NOT NULL DEFAULT 'IDLE'
            );
            """
        )
        self.conn.commit()

    def register(
        self,
        job_id: str,
        name: str,
        goal_template: str,
        *,
        interval_seconds: int = 3600,
        enabled: bool = True,
    ) -> WatcherJob:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO titu_watchers
            (job_id, name, goal_template, interval_seconds, enabled, last_run_at, last_run_id, last_status)
            VALUES (
                ?, ?, ?, ?, ?,
                COALESCE((SELECT last_run_at FROM titu_watchers WHERE job_id = ?), 0),
                (SELECT last_run_id FROM titu_watchers WHERE job_id = ?),
                COALESCE((SELECT last_status FROM titu_watchers WHERE job_id = ?), 'IDLE')
            )
            """,
            (job_id, name, goal_template, interval_seconds, 1 if enabled else 0, job_id, job_id, job_id),
        )
        self.conn.commit()
        return self.get(job_id)  # type: ignore[return-value]

    def get(self, job_id: str) -> WatcherJob | None:
        r = self.conn.execute("SELECT * FROM titu_watchers WHERE job_id = ?", (job_id,)).fetchone()
        if not r:
            return None
        return WatcherJob(
            job_id=r["job_id"],
            name=r["name"],
            goal_template=r["goal_template"],
            interval_seconds=int(r["interval_seconds"]),
            enabled=bool(r["enabled"]),
            last_run_at=float(r["last_run_at"]),
            last_run_id=r["last_run_id"],
            last_status=r["last_status"],
        )

    def list_jobs(self) -> list[WatcherJob]:
        rows = self.conn.execute("SELECT * FROM titu_watchers ORDER BY job_id ASC").fetchall()
        return [
            WatcherJob(
                job_id=r["job_id"],
                name=r["name"],
                goal_template=r["goal_template"],
                interval_seconds=int(r["interval_seconds"]),
                enabled=bool(r["enabled"]),
                last_run_at=float(r["last_run_at"]),
                last_run_id=r["last_run_id"],
                last_status=r["last_status"],
            )
            for r in rows
        ]

    def due_jobs(self, now: float | None = None) -> list[WatcherJob]:
        ts = now if now is not None else time.time()
        return [
            j
            for j in self.list_jobs()
            if j.enabled and (j.last_run_at == 0.0 or (ts - j.last_run_at) >= j.interval_seconds)
        ]

    async def tick(
        self,
        runner: Callable[[WatcherJob], Awaitable[dict[str, Any]]],
        *,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        ts = now if now is not None else time.time()
        fired: list[dict[str, Any]] = []
        for job in self.due_jobs(now=ts):
            res = await runner(job)
            run_id = res.get("run_id")
            status = res.get("status", "COMPLETED")
            self.conn.execute(
                "UPDATE titu_watchers SET last_run_at = ?, last_run_id = ?, last_status = ? WHERE job_id = ?",
                (ts, run_id, status, job.job_id),
            )
            self.conn.commit()
            fired.append({"job_id": job.job_id, "name": job.name, "run_id": run_id, "status": status})
        return fired
