"""Firebase RTDB live-state publisher (PHASES 5, 7, 8, 9).

Same coalescing design as the Supabase-era LiveStateAggregator
(app/live_sync.py, kept for historical/back-compat reference - see
app/main.py for its current disabled status): keep only the newest value
per (race_cd, team_cd) / (race_cd, wind_instrument_cd) in memory, publish
on a fixed interval, one multi-location RTDB `.update()` call per tick
covering every pending key at once (not one write per athlete).

RTDB schema (PHASE 5):
  /live/{raceId}/athletes/{teamId}: {lat, lon, speed, heading, rank,
      deviceId, source, capturedAtMs, updatedAt}
  /live/{raceId}/wind/{instrumentId}: {speed, heading, lat, lon,
      capturedAtMs, updatedAt}
  /raceStatus/{raceId}: {updatedAt, active, source, athleteCount}

Never stores full GPS history, raw frames, or replay data - that's Local
PostgreSQL's job (see app/local_db.py). One live node is overwritten in
place; the tree does not grow with packet count, only with active
race/entity count.

firebase_admin.db calls are synchronous (blocking, backed by `requests`),
so every RTDB call here runs via asyncio.to_thread to avoid blocking the
event loop - the same reason repository calls elsewhere are async httpx.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from firebase_admin import db as firebase_db

from .config import Settings
from .firebase_init import FirebaseState

logger = logging.getLogger(__name__)


@dataclass
class FirebaseLiveMetrics:
    publishes_total: int = 0
    keys_published_total: int = 0
    firebase_errors_total: int = 0
    firebase_last_success: datetime | None = None
    last_publish_latency_ms: float = 0.0
    consecutive_failures: int = 0
    degraded: bool = False


class FirebaseLivePublisher:
    def __init__(self, settings: Settings, firebase_state: FirebaseState) -> None:
        self.settings = settings
        self.firebase_state = firebase_state
        self.metrics = FirebaseLiveMetrics()
        self._pending_athlete: dict[tuple[str, str], dict[str, Any]] = {}
        self._pending_wind: dict[tuple[str, str], dict[str, Any]] = {}
        self._pending_race_status: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._backoff = settings.firebase_retry_min_seconds
        self._next_retry_at = 0.0

    @property
    def available(self) -> bool:
        return self.firebase_state.available

    def update(self, row: dict[str, Any]) -> None:
        """Athlete reading - O(1), no I/O, called from the queue consumer
        for every normalized reading. Only the newest per (race_cd,
        team_cd) survives until the next publish tick."""
        key = (row["race_cd"], row["team_cd"])
        self._pending_athlete[key] = {
            "lat": row.get("latitude"),
            "lon": row.get("longitude"),
            "speed": row.get("sog_knots"),
            "heading": row.get("cog_degree"),
            "rank": row.get("rank"),
            "deviceId": row.get("device_cd"),
            "source": row.get("source", "sailfish"),
            "capturedAtMs": row.get("captured_at_ms"),
            "updatedAt": {".sv": "timestamp"},
        }
        status = self._pending_race_status.setdefault(row["race_cd"], {"athlete_keys": set()})
        status["athlete_keys"].add(row["team_cd"])
        status["source"] = row.get("source", "sailfish")

    def update_wind(self, row: dict[str, Any]) -> None:
        key = (row["race_cd"], row["wind_instrument_cd"])
        self._pending_wind[key] = {
            "speed": row.get("speed_knots"),
            "heading": row.get("direction_degree"),
            "lat": row.get("latitude"),
            "lon": row.get("longitude"),
            "capturedAtMs": row.get("captured_at_ms"),
            "updatedAt": {".sv": "timestamp"},
        }

    async def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._publish_loop(), name="firebase-live-sync")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _publish_loop(self) -> None:
        interval_s = self.settings.firebase_live_sync_interval_ms / 1000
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
            athlete_batch = dict(self._pending_athlete)
            wind_batch = dict(self._pending_wind)
            race_status_batch = {
                race_cd: {
                    "updatedAt": {".sv": "timestamp"},
                    "active": True,
                    "source": status.get("source", "sailfish"),
                    "athleteCount": len(status.get("athlete_keys", set())),
                }
                for race_cd, status in self._pending_race_status.items()
            }
            self._pending_athlete.clear()
            self._pending_wind.clear()
            self._pending_race_status.clear()

        if not self.available:
            # Firebase never configured/failed at startup - keep coalescing
            # in memory (bounded by key count) but don't attempt network
            # calls or grow an unbounded backoff state.
            async with self._lock:
                for key, value in athlete_batch.items():
                    self._pending_athlete.setdefault(key, value)
                for key, value in wind_batch.items():
                    self._pending_wind.setdefault(key, value)
            return

        if self.metrics.consecutive_failures and time.monotonic() < self._next_retry_at:
            async with self._lock:
                for key, value in athlete_batch.items():
                    self._pending_athlete.setdefault(key, value)
                for key, value in wind_batch.items():
                    self._pending_wind.setdefault(key, value)
            return

        # Multi-location update: one network call publishes every pending
        # athlete/wind/status key this tick, not one call per entity.
        updates: dict[str, Any] = {}
        for (race_cd, team_cd), value in athlete_batch.items():
            updates[f"/live/{race_cd}/athletes/{team_cd}"] = value
        for (race_cd, instrument_cd), value in wind_batch.items():
            updates[f"/live/{race_cd}/wind/{instrument_cd}"] = value
        for race_cd, value in race_status_batch.items():
            updates[f"/raceStatus/{race_cd}"] = value

        start = time.monotonic()
        try:
            await asyncio.to_thread(self._write_updates, updates)
            self.metrics.publishes_total += 1
            self.metrics.keys_published_total += len(athlete_batch) + len(wind_batch)
            self.metrics.last_publish_latency_ms = (time.monotonic() - start) * 1000
            self.metrics.firebase_last_success = datetime.now(UTC)
            self.metrics.consecutive_failures = 0
            self.metrics.degraded = False
            self._backoff = self.settings.firebase_retry_min_seconds
        except Exception as exc:
            self.metrics.firebase_errors_total += 1
            self.metrics.consecutive_failures += 1
            self.metrics.degraded = True
            self._backoff = min(self._backoff * 2, self.settings.firebase_retry_max_seconds)
            self._next_retry_at = time.monotonic() + self._backoff
            logger.warning("Firebase RTDB publish failed (backoff %.1fs): %s", self._backoff, exc)
            # Re-merge so the next successful publish sends current values -
            # a fresher update that arrived meanwhile always wins (setdefault
            # keeps whichever value is already newer in pending).
            async with self._lock:
                for key, value in athlete_batch.items():
                    self._pending_athlete.setdefault(key, value)
                for key, value in wind_batch.items():
                    self._pending_wind.setdefault(key, value)

    def _write_updates(self, updates: dict[str, Any]) -> None:
        firebase_db.reference("/", app=self.firebase_state.app).update(updates)

    def status(self) -> dict[str, Any]:
        return {
            "firebase_available": self.available,
            "firebase_init_error": self.firebase_state.init_error,
            "pending_live_keys": len(self._pending_athlete) + len(self._pending_wind),
            "publishes_total": self.metrics.publishes_total,
            "keys_published_total": self.metrics.keys_published_total,
            "firebase_errors_total": self.metrics.firebase_errors_total,
            "firebase_last_success": self.metrics.firebase_last_success.isoformat()
            if self.metrics.firebase_last_success else None,
            "firebase_live_sync_latency_ms": self.metrics.last_publish_latency_ms,
            "consecutive_failures": self.metrics.consecutive_failures,
            "degraded": self.metrics.degraded,
        }
