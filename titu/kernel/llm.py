"""Multi-Provider Async LLM Engine with Circuit-Breaker Failover (Zero External Deps)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
import time
from typing import Any, Callable
import urllib.error
import urllib.request


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    kind: str  # gemini | openai_compat | ollama
    model: str
    api_key_env: str | None = None
    base_url: str | None = None
    timeout: float = 20.0


@dataclass
class CircuitState:
    failures: int = 0
    opened_until: float = 0.0


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class CircuitBreaker:
    """Per-provider failure tracker that opens after threshold failures for cooldown seconds."""

    def __init__(self, *, threshold: int = 3, cooldown_sec: float = 30.0, clock: Callable[[], float] = time.time) -> None:
        self.threshold = threshold
        self.cooldown_sec = cooldown_sec
        self.clock = clock
        self._states: dict[str, CircuitState] = {}

    def is_open(self, key: str) -> bool:
        st = self._states.get(key)
        return bool(st and self.clock() < st.opened_until)

    def record_success(self, key: str) -> None:
        self._states[key] = CircuitState(failures=0, opened_until=0.0)

    def record_failure(self, key: str) -> None:
        st = self._states.setdefault(key, CircuitState())
        st.failures += 1
        if st.failures >= self.threshold:
            st.opened_until = self.clock() + self.cooldown_sec

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = self.clock()
        return {
            k: {"failures": v.failures, "open": now < v.opened_until, "opened_until": v.opened_until}
            for k, v in self._states.items()
        }


def default_providers_from_env() -> list[ProviderSpec]:
    """Builds ordered provider failover chain from available environment variables."""
    providers: list[ProviderSpec] = []
    if os.environ.get("GEMINI_API_KEY"):
        providers.append(
            ProviderSpec(
                name="gemini-flash",
                kind="gemini",
                model=os.environ.get("TITU_GEMINI_MODEL", "gemini-2.5-flash"),
                api_key_env="GEMINI_API_KEY",
            )
        )
    if os.environ.get("OPENAI_API_KEY"):
        providers.append(
            ProviderSpec(
                name="openai-compat",
                kind="openai_compat",
                model=os.environ.get("TITU_OPENAI_MODEL", "gpt-4o-mini"),
                api_key_env="OPENAI_API_KEY",
                base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            )
        )
    if os.environ.get("TITU_OLLAMA_MODEL"):
        providers.append(
            ProviderSpec(
                name="ollama-local",
                kind="ollama",
                model=os.environ["TITU_OLLAMA_MODEL"],
                base_url=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            )
        )
    return providers


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=raw, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        retryable = exc.code in (408, 429, 500, 502, 503, 504)
        raise ProviderError(f"HTTP {exc.code} from {url}", retryable=retryable) from exc
    except Exception as exc:
        raise ProviderError(f"Transport error for {url}: {exc}", retryable=True) from exc


def _default_transport(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> str:
    api_key = os.environ.get(spec.api_key_env, "") if spec.api_key_env else ""
    if spec.kind == "gemini":
        if not api_key:
            raise ProviderError("Missing GEMINI_API_KEY", retryable=False)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.model}:generateContent?key={api_key}"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
        }
        data = _http_post_json(url, payload, {}, spec.timeout)
        return data["candidates"][0]["content"]["parts"][0]["text"]

    if spec.kind == "openai_compat":
        if not api_key:
            raise ProviderError(f"Missing {spec.api_key_env}", retryable=False)
        base = (spec.base_url or "https://api.openai.com/v1").rstrip("/")
        payload = {
            "model": spec.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = _http_post_json(f"{base}/chat/completions", payload, {"Authorization": f"Bearer {api_key}"}, spec.timeout)
        return data["choices"][0]["message"]["content"]

    if spec.kind == "ollama":
        base = (spec.base_url or "http://127.0.0.1:11434").rstrip("/")
        payload = {
            "model": spec.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        data = _http_post_json(f"{base}/api/chat", payload, {}, spec.timeout)
        return data["message"]["content"]

    raise ProviderError(f"Unsupported provider kind: {spec.kind}", retryable=False)


TransportFn = Callable[[ProviderSpec, str, str], str]


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    live: bool = True


class MultiProviderLLM:
    """Async multi-provider router with circuit-breaker failover and graceful offline fallback."""

    def __init__(
        self,
        providers: list[ProviderSpec] | None = None,
        *,
        transport: TransportFn = _default_transport,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.providers = providers if providers is not None else default_providers_from_env()
        self.transport = transport
        self.breaker = breaker or CircuitBreaker()

    async def complete(self, system_prompt: str, user_prompt: str) -> LLMResult | None:
        """Tries configured providers in order; returns None cleanly if none configured or all fail."""
        if not self.providers:
            return None

        for spec in self.providers:
            if self.breaker.is_open(spec.name):
                continue
            try:
                text = await asyncio.to_thread(self.transport, spec, system_prompt, user_prompt)
                self.breaker.record_success(spec.name)
                return LLMResult(text=text.strip(), provider=spec.name, model=spec.model, live=True)
            except ProviderError as exc:
                if exc.retryable:
                    self.breaker.record_failure(spec.name)
                continue
            except Exception:
                self.breaker.record_failure(spec.name)
                continue
        return None
