"""Automatic context compaction for long-running personal assistant sessions."""

from __future__ import annotations

from typing import Any


def _byte_size(msg: dict[str, Any]) -> int:
    return len(str(msg.get("content", "")).encode("utf-8"))


def compact_history(
    messages: list[dict[str, Any]],
    *,
    budget_bytes: int = 12000,
    keep_recent: int = 4,
) -> tuple[list[dict[str, Any]], bool]:
    """Compacts older turns while preserving system/pinned instructions and recent turns."""
    total = sum(_byte_size(m) for m in messages)
    if total <= budget_bytes or len(messages) <= keep_recent + 1:
        return list(messages), False

    pinned = [m for m in messages if m.get("role") == "system" or m.get("pinned")]
    non_pinned = [m for m in messages if not (m.get("role") == "system" or m.get("pinned"))]
    recent = non_pinned[-keep_recent:] if keep_recent > 0 else []
    older = non_pinned[:-keep_recent] if keep_recent > 0 else non_pinned

    if not older:
        return list(messages), False

    digest_lines: list[str] = []
    for idx, turn in enumerate(older, start=1):
        role = turn.get("role", "user")
        snippet = str(turn.get("content", "")).strip().replace("\n", " ")[:120]
        digest_lines.append(f"{idx}. [{role}] {snippet}")

    compacted_msg = {
        "role": "system",
        "compacted": True,
        "content": "Compacted earlier session turns:\n" + "\n".join(digest_lines),
    }

    result = [*pinned, compacted_msg, *recent]
    while sum(_byte_size(m) for m in result) > budget_bytes and len(digest_lines) > 1:
        digest_lines.pop(0)
        compacted_msg["content"] = "Compacted earlier session turns:\n" + "\n".join(digest_lines)
    return result, True
