"""Workspace-jailed file tools with strict path-traversal protection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .registry import ToolRegistry, ToolSpec


def _resolve_in_root(root: Path, rel_path: str) -> Path:
    base = root.resolve()
    target = (base / rel_path).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"Path traversal blocked: '{rel_path}' escapes workspace root.")
    return target


def register_workspace_tools(registry: ToolRegistry, root: Path) -> None:
    base = root.resolve()

    def list_files(args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).lower()
        limit = min(int(args.get("limit", 100)), 500)
        found: list[str] = []
        for p in sorted(base.rglob("*")):
            if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
                rel = p.relative_to(base).as_posix()
                if not query or query in rel.lower():
                    found.append(rel)
                    if len(found) >= limit:
                        break
        return {"root": str(base), "files": found, "count": len(found)}

    def read_file(args: dict[str, Any]) -> dict[str, Any]:
        target = _resolve_in_root(base, str(args["path"]))
        if not target.is_file():
            raise FileNotFoundError(f"File not found: '{args['path']}'")
        max_bytes = min(int(args.get("max_bytes", 32000)), 65536)
        raw = target.read_bytes()
        text = raw[:max_bytes].decode("utf-8", errors="replace")
        return {"path": str(args["path"]), "content": text, "truncated": len(raw) > max_bytes}

    def write_file(args: dict[str, Any]) -> dict[str, Any]:
        target = _resolve_in_root(base, str(args["path"]))
        target.parent.mkdir(parents=True, exist_ok=True)
        content = str(args["content"])
        target.write_text(content, encoding="utf-8")
        return {"path": str(args["path"]), "bytes_written": len(content.encode("utf-8"))}

    registry.register(
        ToolSpec(
            name="workspace_list_files",
            description="List files inside the active project workspace.",
            handler=list_files,
            risk_level="LOW",
        )
    )
    registry.register(
        ToolSpec(
            name="workspace_read_file",
            description="Read a bounded UTF-8 file inside the active project workspace.",
            handler=read_file,
            risk_level="LOW",
        )
    )
    registry.register(
        ToolSpec(
            name="workspace_write_file",
            description="Create or update a file inside the active project workspace.",
            handler=write_file,
            risk_level="MEDIUM",
            allowed_roles=("TituCoordinator", "TarkCodeLogicAgent", "RevisionAgent"),
        )
    )
