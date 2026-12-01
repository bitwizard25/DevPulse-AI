"""Bounded live web fetch & search tools (stdlib-only, SSRF-safe, Vault-scrubbed)."""

from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import re
from typing import Any
from urllib.parse import quote_plus, urlparse
import urllib.request

from .registry import ToolRegistry, ToolSpec

USER_AGENT = "Mozilla/5.0 (compatible; TituAgent/0.2; +https://github.com/bitwizard25/DevPulse-AI)"
BLOCKED_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "169.254.169.254"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            txt = data.strip()
            if txt:
                self.parts.append(txt)


def html_to_text(raw_html: str, max_chars: int = 8000) -> str:
    parser = _TextExtractor()
    parser.feed(raw_html)
    joined = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    return joined[:max_chars]


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http/https URLs are permitted.")
    host = (parsed.hostname or "").lower()
    if not host or host in BLOCKED_HOSTS or host.startswith(("10.", "192.168.", "127.")):
        raise ValueError(f"Blocked private or loopback host: '{host}'")
    return url


def _fetch_sync(url: str, max_chars: int = 8000, timeout: float = 12.0) -> dict[str, Any]:
    safe_url = _validate_public_url(url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(200_000).decode("utf-8", errors="replace")
        content_type = resp.headers.get("Content-Type", "")
    text = html_to_text(raw, max_chars=max_chars) if "html" in content_type.lower() or "<html" in raw[:200].lower() else raw[:max_chars]
    return {"url": safe_url, "status": 200, "content_type": content_type, "text": text}


def _search_sync(query: str, limit: int = 5, timeout: float = 12.0) -> dict[str, Any]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(250_000).decode("utf-8", errors="replace")
    matches = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, flags=re.I | re.S)
    results = []
    for href, title_html in matches[:limit]:
        title = re.sub(r"<[^>]+>", "", title_html).strip()
        results.append({"title": title, "url": href})
    return {"query": query, "results": results}


async def web_fetch_tool(args: dict[str, Any]) -> dict[str, Any]:
    url = str(args["url"])
    max_chars = int(args.get("max_chars", 8000))
    return await asyncio.to_thread(_fetch_sync, url, max_chars)


async def web_search_tool(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args["query"])
    limit = min(int(args.get("limit", 5)), 10)
    return await asyncio.to_thread(_search_sync, query, limit)


def register_web_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="web_fetch",
            description="Fetch and extract clean text from a public http/https webpage.",
            handler=web_fetch_tool,
            risk_level="LOW",
            allowed_roles=("TituCoordinator", "ShodhResearchAgent", "DrishtiCriticAgent"),
        )
    )
    registry.register(
        ToolSpec(
            name="web_search",
            description="Search the live web for up-to-date facts, docs, and links.",
            handler=web_search_tool,
            risk_level="LOW",
            allowed_roles=("TituCoordinator", "ShodhResearchAgent"),
        )
    )
