"""In-process fan-out for durable run events.

The ledger remains the source of truth. This broker only reduces latency for
connected Mission Control clients; reconnecting clients replay from SQLite.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any


class EventBroker:
    """Fan out newly persisted events to run-specific subscribers."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(
            set
        )
        self._lock = asyncio.Lock()

    async def publish(self, event: dict[str, Any]) -> None:
        """Publish a persisted event without blocking a run on slow clients."""

        run_id = str(event["run_id"])
        async with self._lock:
            subscribers = tuple(self._subscribers.get(run_id, set()))
        for queue in subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A client can reconnect and replay the canonical ledger.
                continue

    async def subscribe(self, run_id: str) -> AsyncIterator[dict[str, Any]]:
        """Yield newly persisted events for one run until the client disconnects."""

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        async with self._lock:
            self._subscribers[run_id].add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            async with self._lock:
                self._subscribers[run_id].discard(queue)
                if not self._subscribers[run_id]:
                    self._subscribers.pop(run_id, None)


broker = EventBroker()
