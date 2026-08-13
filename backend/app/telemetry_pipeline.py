"""Wires together TelemetryQueue -> LocalTelemetryWriter + a live publisher.

This is the single object collector.py and hawkcast.py call into for every
reading, so both SailFish and Hawkcast readings flow through one common
pipeline (PHASE 10), tagged with `source`.

Ingest ordering, matching the diagram in the refactor brief:
  source packet -> ingest_athlete/ingest_wind/ingest_raw (accept, <20ms)
      -> queue.enqueue_nowait (<5ms, non-blocking)
      -> _consume_loop dequeues -> local_db.enqueue (buffered, async flush)
                                 -> live_publisher.update (in-memory, high-priority only)

`live_publisher` is duck-typed (update/update_wind/status) - as of the
Firebase migration this is app.firebase_live.FirebaseLivePublisher, wired
in main.py. app.live_sync.LiveStateAggregator (Supabase) still exists for
historical/back-compat reference but is no longer bound here by default;
main.py no longer calls bind_live_sync in the primary runtime path.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from .config import Settings
from .local_db import LocalTelemetryWriter
from .telemetry_queue import TelemetryQueue

logger = logging.getLogger(__name__)


class LivePublisher(Protocol):
    def update(self, row: dict[str, Any]) -> None: ...
    def update_wind(self, row: dict[str, Any]) -> None: ...
    def status(self) -> dict[str, Any]: ...


@dataclass
class IngestMetrics:
    packets_total: int = 0
    dropped_raw_total: int = 0
    dropped_normalized_total: int = 0
    _window_start: float = 0.0
    _window_count: int = 0
    packets_per_second: float = 0.0


class TelemetryPipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.queue = TelemetryQueue(
            high_maxsize=settings.telemetry_queue_maxsize,
            low_maxsize=settings.telemetry_low_priority_queue_maxsize,
        )
        self.local_db = LocalTelemetryWriter(settings)
        self.live_publisher: LivePublisher | None = None  # set in main.py
        self.metrics = IngestMetrics(_window_start=time.monotonic())
        self._consumer_task: asyncio.Task[None] | None = None
        self._retention_task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def bind_live_publisher(self, live_publisher: LivePublisher) -> None:
        self.live_publisher = live_publisher

    async def start(self) -> None:
        await self.local_db.start()
        self._stop.clear()
        self._consumer_task = asyncio.create_task(self._consume_loop(), name="telemetry-consumer")
        self._retention_task = asyncio.create_task(self._retention_loop(), name="telemetry-retention")

    async def shutdown(self) -> None:
        self._stop.set()
        for task in (self._consumer_task, self._retention_task):
            if task:
                task.cancel()
        await asyncio.gather(
            *(t for t in (self._consumer_task, self._retention_task) if t), return_exceptions=True
        )
        await self.local_db.shutdown()

    # -- Producer side: called directly from collector.py / hawkcast.py -----

    def ingest_athlete(self, row: dict[str, Any]) -> bool:
        """Accepts a normalized athlete reading. Target <20ms - this only
        does dict construction and a non-blocking queue put, no I/O."""
        self._record_packet()
        accepted = self.queue.enqueue_nowait("athlete", row)
        if not accepted:
            self.metrics.dropped_normalized_total += 1
            logger.warning("Dropped normalized athlete reading for race %s - queue full", row.get("race_cd"))
        return accepted

    def ingest_wind(self, row: dict[str, Any]) -> bool:
        self._record_packet()
        accepted = self.queue.enqueue_nowait("wind", row)
        if not accepted:
            self.metrics.dropped_normalized_total += 1
        return accepted

    def ingest_raw(self, race_cd: str, source: str, topic: str | None, phase: str, payload: Any) -> bool:
        """Raw/debug frames use the low-priority queue and are allowed to
        drop under pressure (PHASE 2) - they never block normalized
        telemetry, and are skipped entirely when SUPABASE_RAW_MESSAGES is
        irrelevant here (raw frames always go local-only, see local_db)."""
        row = {
            "race_cd": race_cd,
            "source": source,
            "topic": topic,
            "phase": phase,
            "payload": payload,
            "received_at": datetime.now(UTC),
        }
        accepted = self.queue.enqueue_nowait("raw", row)
        if not accepted:
            self.metrics.dropped_raw_total += 1
        return accepted

    def _record_packet(self) -> None:
        self.metrics.packets_total += 1
        self.metrics._window_count += 1
        elapsed = time.monotonic() - self.metrics._window_start
        if elapsed >= 1.0:
            self.metrics.packets_per_second = self.metrics._window_count / elapsed
            self.metrics._window_count = 0
            self.metrics._window_start = time.monotonic()

    # -- Consumer side --------------------------------------------------

    async def _consume_loop(self) -> None:
        while not self._stop.is_set():
            item = await self.queue.dequeue(timeout=0.05)
            if item is None:
                continue
            if item.kind in ("athlete", "wind"):
                self.local_db.enqueue(item)
                if self.live_publisher is not None:
                    if item.kind == "athlete":
                        self.live_publisher.update(item.payload)
                    else:
                        self.live_publisher.update_wind(item.payload)
            elif item.kind == "raw":
                self.local_db.enqueue(item)
            await self.local_db.maybe_flush_on_size()

    async def _retention_loop(self) -> None:
        """Runs off the local writer's own pool - independent of Supabase
        availability per PHASE 15."""
        interval_s = 3600
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_s)
                return
            except TimeoutError:
                pass
            try:
                deleted = await self.local_db.purge_expired()
                if any(deleted.values()):
                    logger.info("Local telemetry retention purge: %s", deleted)
            except Exception:
                logger.exception("Local telemetry retention purge failed")

    # -- Health -----------------------------------------------------------

    def status(self) -> dict[str, Any]:
        return {
            "packets_total": self.metrics.packets_total,
            "packets_per_second": round(self.metrics.packets_per_second, 2),
            "dropped_raw_packets_total": self.metrics.dropped_raw_total,
            "dropped_normalized_packets_total": self.metrics.dropped_normalized_total,
            "queue": self.queue.snapshot(),
            "local_db": {
                "available": self.local_db.available,
                "batches_written": self.local_db.metrics.batches_written,
                "rows_written": self.local_db.metrics.rows_written,
                "write_errors": self.local_db.metrics.write_errors,
                "last_batch_size": self.local_db.metrics.last_batch_size,
                "last_write_latency_ms": round(self.local_db.metrics.last_write_latency_ms, 2),
                "last_write_at": self.local_db.metrics.last_write_at.isoformat()
                if self.local_db.metrics.last_write_at else None,
            },
            "live_publisher": self.live_publisher.status() if self.live_publisher else None,
        }
