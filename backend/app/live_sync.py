"""Live-state aggregator + Supabase coalescing publisher (PHASES 5-7).

Supabase stores *current* state, not the telemetry stream: one row per
(race_cd, team_cd), overwritten in place. This module keeps that current
state in memory (updated on every dequeued reading, effectively free) and
publishes it to Supabase on a fixed interval, publishing only the latest
value per key each tick - "coalescing". If ten packets arrive for the same
boat between two publish ticks, nine are simply overwritten in memory and
never turn into nine Supabase writes.

On Supabase failure, the publish loop backs off exponentially and keeps
only the latest pending state per key - it never accumulates a backlog to
replay, so recovery publishes "where things are now", not "everything that
happened while you were down" (PHASE 7's core requirement).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .repository import Repository

logger = logging.getLogger(__name__)

LIVE_ATHLETE_TABLE = "live_athlete_state"
LIVE_ATHLETE_UPSERT_KEY = "race_cd,team_cd"
LIVE_WIND_TABLE = "live_wind_state"
LIVE_WIND_UPSERT_KEY = "race_cd,wind_instrument_cd"

# Column sets match the actual Supabase schema (supabase/migrations/
# 202607280001_initial_schema.sql + 202607290011_athlete_vmc.sql +
# 202608130001_live_state_decouple_from_readings.sql) exactly. Both tables
# used to be populated by a trigger on athlete_readings/wind_readings and
# carry a `reading_id` FK to that table's `id` - the new pipeline never
# inserts into athlete_readings/wind_readings anymore, so `reading_id` is
# omitted here (it's nullable as of the migration above) rather than
# fabricated. team_name/sail_no/nationality are intentionally NOT sent -
# the frontend joins those from `teams` (see get_public_race_internal),
# and live_athlete_state/live_wind_state never had those columns.


@dataclass
class LiveSyncMetrics:
    publishes_total: int = 0
    keys_published_total: int = 0
    supabase_errors_total: int = 0
    supabase_last_success: datetime | None = None
    last_publish_latency_ms: float = 0.0
    consecutive_failures: int = 0
    degraded: bool = False


class LiveStateAggregator:
    def __init__(self, settings: Settings, repository: Repository) -> None:
        self.settings = settings
        self.repository = repository
        self.metrics = LiveSyncMetrics()
        self._pending_athlete: dict[tuple[str, str], dict[str, Any]] = {}
        self._pending_wind: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._backoff = settings.supabase_retry_min_seconds
        self._next_retry_at = 0.0

    def update(self, row: dict[str, Any]) -> None:
        """Called synchronously from the queue consumer for every normalized
        athlete reading - O(1), no I/O, safe to call at any packet rate.
        Only the newest row per (race_cd, team_cd) survives until the next
        publish tick."""
        key = (row["race_cd"], row["team_cd"])
        self._pending_athlete[key] = {
            "race_cd": row["race_cd"],
            "team_cd": row["team_cd"],
            "captured_at_ms": row.get("captured_at_ms"),
            "sog_knots": row.get("sog_knots"),
            "cog_degree": row.get("cog_degree"),
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
            "relative_signed_degree": row.get("relative_signed_degree"),
            "relative_angle_degree": row.get("relative_angle_degree"),
            "upwind_vmg_knots": row.get("upwind_vmg_knots"),
            "vmc_knots": row.get("vmc_knots"),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def update_wind(self, row: dict[str, Any]) -> None:
        """Same coalescing as update(), for wind_instruments -> live_wind_state."""
        key = (row["race_cd"], row["wind_instrument_cd"])
        self._pending_wind[key] = {
            "race_cd": row["race_cd"],
            "wind_instrument_cd": row["wind_instrument_cd"],
            "captured_at_ms": row.get("captured_at_ms"),
            "speed_knots": row.get("speed_knots"),
            "direction_degree": row.get("direction_degree"),
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    async def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._publish_loop(), name="live-sync")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _publish_loop(self) -> None:
        interval_s = self.settings.live_sync_interval_ms / 1000
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_s)
                return
            except TimeoutError:
                pass
            await self._publish_once()

    async def _publish_once(self) -> None:
        async with self._lock:
            if not self._pending_athlete and not self._pending_wind:
                return
            athlete_batch = list(self._pending_athlete.values())
            wind_batch = list(self._pending_wind.values())
            self._pending_athlete.clear()
            self._pending_wind.clear()

        if self.metrics.consecutive_failures and time.monotonic() < self._next_retry_at:
            # Exponential backoff: skip this tick until enough wall time has
            # passed, but keep coalescing in the background (update() still
            # runs) - only *publishing* is paused, never ingestion.
            async with self._lock:
                for row in athlete_batch:
                    self._pending_athlete.setdefault((row["race_cd"], row["team_cd"]), row)
                for row in wind_batch:
                    self._pending_wind.setdefault((row["race_cd"], row["wind_instrument_cd"]), row)
            return

        start = time.monotonic()
        try:
            if athlete_batch:
                await self.repository.upsert_batches(LIVE_ATHLETE_TABLE, athlete_batch, LIVE_ATHLETE_UPSERT_KEY)
            if wind_batch:
                await self.repository.upsert_batches(LIVE_WIND_TABLE, wind_batch, LIVE_WIND_UPSERT_KEY)
            self.metrics.publishes_total += 1
            self.metrics.keys_published_total += len(athlete_batch) + len(wind_batch)
            self.metrics.last_publish_latency_ms = (time.monotonic() - start) * 1000
            self.metrics.supabase_last_success = datetime.now(UTC)
            self.metrics.consecutive_failures = 0
            self.metrics.degraded = False
            self._backoff = self.settings.supabase_retry_min_seconds
        except Exception as exc:
            self.metrics.supabase_errors_total += 1
            self.metrics.consecutive_failures += 1
            self.metrics.degraded = True
            self._backoff = min(self._backoff * 2, self.settings.supabase_retry_max_seconds)
            self._next_retry_at = time.monotonic() + self._backoff
            logger.warning("Live-state publish to Supabase failed (backoff %.1fs): %s", self._backoff, exc)
            # Re-merge the failed batch back into pending so the *next*
            # successful publish sends current values - but a fresher update
            # for the same key that arrived meanwhile wins (setdefault keeps
            # whatever's newest in pending), so we never regress to a stale
            # value once we recover.
            async with self._lock:
                for row in athlete_batch:
                    self._pending_athlete.setdefault((row["race_cd"], row["team_cd"]), row)
                for row in wind_batch:
                    self._pending_wind.setdefault((row["race_cd"], row["wind_instrument_cd"]), row)

    def status(self) -> dict[str, Any]:
        return {
            "pending_keys": len(self._pending_athlete) + len(self._pending_wind),
            "publishes_total": self.metrics.publishes_total,
            "keys_published_total": self.metrics.keys_published_total,
            "supabase_errors_total": self.metrics.supabase_errors_total,
            "supabase_last_success": self.metrics.supabase_last_success.isoformat()
            if self.metrics.supabase_last_success else None,
            "last_publish_latency_ms": self.metrics.last_publish_latency_ms,
            "consecutive_failures": self.metrics.consecutive_failures,
            "degraded": self.metrics.degraded,
        }
