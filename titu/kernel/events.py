"""Async EventBus for non-blocking swarm coordination and live telemetry."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
import time
from typing import Any, Awaitable, Callable

EventHandler = Callable[["Event"], Awaitable[None] | None]


@dataclass(frozen=True)
class Event:
    topic: str
    sender: str
    payload: dict[str, Any]
    run_id: str = ""
    seq: int = 0
    timestamp: float = field(default_factory=time.time)


class EventBus:
    """In-process async pub/sub bus supporting exact topics and '*' wildcard subscribers."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._seq = 0
        self.history: list[Event] = []

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        self._subscribers[topic].append(handler)

    async def publish(
        self,
        topic: str,
        sender: str,
        payload: dict[str, Any],
        *,
        run_id: str = "",
    ) -> Event:
        self._seq += 1
        ev = Event(topic=topic, sender=sender, payload=payload, run_id=run_id, seq=self._seq)
        self.history.append(ev)

        handlers = [*self._subscribers.get(topic, ()), *self._subscribers.get("*", ())]
        coros = []
        for fn in handlers:
            res = fn(ev)
            if asyncio.iscoroutine(res):
                coros.append(res)
        if coros:
            await asyncio.gather(*coros)
        return ev
