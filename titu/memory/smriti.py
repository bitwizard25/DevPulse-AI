"""Smriti — 3-Tier Personal Memory Store (Vault-scrubbed, SQLite-backed)."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
import sqlite3
import time
from typing import Any

from ..kernel.policy import Vault


@dataclass
class MemoryRecord:
    memory_id: str
    category: str  # profile | preference | project | routine | episode
    title: str
    content: str
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    updated_at: float = field(default_factory=time.time)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_+#.-]+", (text or "").lower()) if len(t) > 1}


class SmritiMemory:
    """Cross-project personal memory with Vault redaction, pinned boost, auto-capture, and forget."""

    def __init__(self, conn: sqlite3.Connection, vault: Vault | None = None) -> None:
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
        self.vault = vault or Vault()
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS smriti_memories (
                memory_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                pinned INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            );
            """
        )
        self.conn.commit()

    def upsert(
        self,
        category: str,
        title: str,
        content: str,
        *,
        tags: list[str] | None = None,
        pinned: bool = False,
        memory_id: str | None = None,
    ) -> MemoryRecord:
        safe_title = self.vault.scrub(title.strip())
        safe_content = self.vault.scrub(content.strip())
        mid = memory_id or hashlib.sha256(f"{category}:{safe_title.lower()}".encode()).hexdigest()[:12]
        clean_tags = sorted({t.lower().strip() for t in (tags or []) if t.strip()})
        now = time.time()
        self.conn.execute(
            """
            INSERT OR REPLACE INTO smriti_memories
            (memory_id, category, title, content, tags_json, pinned, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, category, safe_title, safe_content, json.dumps(clean_tags), 1 if pinned else 0, now),
        )
        self.conn.commit()
        return MemoryRecord(
            memory_id=mid,
            category=category,
            title=safe_title,
            content=safe_content,
            tags=clean_tags,
            pinned=pinned,
            updated_at=now,
        )

    def delete(self, memory_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM smriti_memories WHERE memory_id = ?", (memory_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def list_all(self, category: str | None = None) -> list[MemoryRecord]:
        if category:
            rows = self.conn.execute(
                "SELECT * FROM smriti_memories WHERE category = ? ORDER BY pinned DESC, updated_at DESC",
                (category,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM smriti_memories ORDER BY pinned DESC, updated_at DESC"
            ).fetchall()
        return [
            MemoryRecord(
                memory_id=r["memory_id"],
                category=r["category"],
                title=r["title"],
                content=r["content"],
                tags=json.loads(r["tags_json"]),
                pinned=bool(r["pinned"]),
                updated_at=float(r["updated_at"]),
            )
            for r in rows
        ]

    def recall(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        q_toks = _tokens(query)
        scored: list[tuple[float, MemoryRecord]] = []
        now = time.time()
        for item in self.list_all():
            d_toks = _tokens(f"{item.title} {item.content} {' '.join(item.tags)} {item.category}")
            overlap = len(q_toks & d_toks)
            score = (overlap / max(1, len(q_toks))) + (0.35 if item.pinned else 0.0) + max(0.0, 0.1 - ((now - item.updated_at) / 86400.0) * 0.01)
            if overlap > 0 or item.pinned:
                scored.append((round(score, 4), item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "memory_id": it.memory_id,
                "category": it.category,
                "title": it.title,
                "content": it.content,
                "tags": it.tags,
                "pinned": it.pinned,
                "relevance": sc,
            }
            for sc, it in scored[:limit]
        ]

    def auto_capture(self, text: str) -> MemoryRecord | None:
        m = re.search(r"\bremember(?:\s+that)?\s+(.+)", text or "", flags=re.IGNORECASE)
        if not m:
            return None
        fact = m.group(1).strip().rstrip(".")
        if len(fact) < 4:
            return None
        title = fact[:48] + ("..." if len(fact) > 48 else "")
        return self.upsert(
            category="preference",
            title=f"User note: {title}",
            content=fact,
            tags=["user-stated", "auto-captured"],
            pinned=True,
        )

    def forget_matching(self, text: str) -> list[str]:
        """Deletes memories matching an explicit 'forget ...' instruction (transparent memory UX)."""
        m = re.search(r"\bforget(?:\s+that|\s+about)?\s+(.+)", text or "", flags=re.IGNORECASE)
        if not m:
            return []
        target_tokens = _tokens(m.group(1))
        if not target_tokens:
            return []
        deleted_titles: list[str] = []
        for item in self.list_all():
            item_tokens = _tokens(f"{item.title} {item.content} {' '.join(item.tags)}")
            if len(target_tokens & item_tokens) >= max(1, min(2, len(target_tokens))):
                if self.delete(item.memory_id):
                    deleted_titles.append(item.title)
        return deleted_titles
