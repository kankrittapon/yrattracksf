"""Bounded async ingest queue between SailFish/Hawkcast readers and the
local-Postgres writer + live-state aggregator.

Two queues, not one, per PHASE 2: normalized telemetry (position, race
state, ranking) must never be silently dropped under normal load, while raw
debug frames are allowed to degrade first under pressure so they can never
block or starve the high-value queue.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

import asyncio

Kind = Literal["athlete", "wind", "raw"]
Priority = Literal["high", "low"]

_PRIORITY_BY_KIND: dict[Kind, Priority] = {"athlete": "high", "wind": "high", "raw": "low"}


@dataclass
class QueuedItem:
    kind: Kind
    payload: dict[str, Any]
    enqueued_at: float = field(default_factory=time.monotonic)


@dataclass
class QueueMetrics:
    capacity: int
    depth: int = 0
    enqueued_total: int = 0
    dequeued_total: int = 0
    dropped_total: int = 0
    oldest_item_age_ms: float = 0.0


class TelemetryQueue:
    """Wraps two bounded asyncio.Queue instances (high/low priority) behind
    one enqueue/dequeue API. dequeue() always drains high priority first."""

    def __init__(self, high_maxsize: int, low_maxsize: int) -> None:
        self._high: asyncio.Queue[QueuedItem] = asyncio.Queue(maxsize=high_maxsize)
        self._low: asyncio.Queue[QueuedItem] = asyncio.Queue(maxsize=low_maxsize)
        self.high_metrics = QueueMetrics(capacity=high_maxsize)
        self.low_metrics = QueueMetrics(capacity=low_maxsize)
        self._not_empty = asyncio.Event()

    def _queue_and_metrics(self, kind: Kind) -> tuple[asyncio.Queue, QueueMetrics]:
        priority = _PRIORITY_BY_KIND[kind]
        return (self._high, self.high_metrics) if priority == "high" else (self._low, self.low_metrics)

    def enqueue_nowait(self, kind: Kind, payload: dict[str, Any]) -> bool:
        """Non-blocking producer call (PHASE 2: "non-blocking or short-timeout
        producer behavior"). Returns False (and records a drop) if the
        relevant queue is full instead of blocking the collector's message
        loop - a full high-priority queue means the system is already
        overloaded, and blocking the WebSocket reader would only make it
        worse by delaying the next status/heartbeat check."""
        queue, metrics = self._queue_and_metrics(kind)
        item = QueuedItem(kind=kind, payload=payload)
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            metrics.dropped_total += 1
            return False
        metrics.enqueued_total += 1
        metrics.depth = queue.qsize()
        self._not_empty.set()
        return True

    async def dequeue(self, timeout: float = 0.05) -> QueuedItem | None:
        """High priority drained first; falls back to low priority; returns
        None on timeout so the consumer loop can flush on a timer even when
        idle."""
        for queue, metrics in (
            (self._high, self.high_metrics),
            (self._low, self.low_metrics),
        ):
            if not queue.empty():
                item = queue.get_nowait()
                metrics.dequeued_total += 1
                metrics.depth = queue.qsize()
                return item
        try:
            item = await asyncio.wait_for(self._high.get(), timeout=timeout)
            self.high_metrics.dequeued_total += 1
            self.high_metrics.depth = self._high.qsize()
            return item
        except TimeoutError:
            return None

    def oldest_age_ms(self) -> float:
        oldest = None
        for queue in (self._high, self._low):
            if queue._queue:  # noqa: SLF001 - stdlib deque, no public peek API
                candidate = queue._queue[0].enqueued_at
                if oldest is None or candidate < oldest:
                    oldest = candidate
        if oldest is None:
            return 0.0
        return (time.monotonic() - oldest) * 1000

    def snapshot(self) -> dict[str, Any]:
        self.high_metrics.depth = self._high.qsize()
        self.low_metrics.depth = self._low.qsize()
        self.high_metrics.oldest_item_age_ms = self.oldest_age_ms()
        return {
            "high_priority": vars(self.high_metrics).copy(),
            "low_priority": vars(self.low_metrics).copy(),
        }
