"""Local-PostgreSQL-first telemetry storage.

This is the write path that must keep working even when Supabase is fully
unavailable: LocalTelemetryWriter batch-inserts queued telemetry into the
ai-brain archive Postgres (see archive_schema.sql for the tables) on a
hybrid flush policy (batch size OR flush interval, whichever comes first),
and exposes simple downsampled read queries for the history/replay API.

Deliberately independent of app.repository.Repository - no Supabase
involvement anywhere in this module.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from .config import Settings
from .telemetry_queue import QueuedItem

logger = logging.getLogger(__name__)


ATHLETE_INSERT_COLUMNS = (
    "race_cd", "team_cd", "team_name", "sail_no", "device_cd", "nationality",
    "source", "captured_at_ms", "received_at_ms", "sog_knots", "cog_degree",
    "latitude", "longitude", "relative_signed_degree", "relative_angle_degree",
    "upwind_vmg_knots", "vmc_knots", "wind_reading_captured_at_ms", "rank", "phase",
)

WIND_INSERT_COLUMNS = (
    "race_cd", "wind_instrument_cd", "wind_instrument_name", "device_cd",
    "roll_type", "source", "captured_at_ms", "received_at_ms", "speed_knots",
    "direction_degree", "latitude", "longitude", "phase",
)

RAW_INSERT_COLUMNS = ("race_cd", "source", "topic", "phase", "payload", "received_at")


@dataclass
class WriterMetrics:
    batches_written: int = 0
    rows_written: int = 0
    write_errors: int = 0
    last_batch_size: int = 0
    last_write_latency_ms: float = 0.0
    last_write_at: datetime | None = None


def _insert_sql(table: str, columns: tuple[str, ...], conflict_cols: str | None) -> str:
    placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
    sql = f"insert into {table} ({', '.join(columns)}) values ({placeholders})"
    if conflict_cols:
        sql += f" on conflict ({conflict_cols}) do nothing"
    return sql


class LocalTelemetryWriter:
    """Batches queued telemetry items and flushes them to local Postgres.

    Flush policy is hybrid: whichever of (batch size reached, flush interval
    elapsed) happens first. Latency matters more than batch efficiency here -
    see PHASE 4 in the refactor brief - so the interval is short (default
    150ms) rather than tuned for throughput.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.pool: asyncpg.Pool | None = None
        self.available = False
        self.metrics = WriterMetrics()
        self._buffers: dict[str, list[tuple]] = {"athlete": [], "wind": [], "raw": []}
        self._buffer_opened_at: float | None = None
        self._lock = asyncio.Lock()
        self._flush_task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if not self.settings.local_database_url:
            logger.warning("LOCAL_DATABASE_URL is not set - local telemetry persistence disabled")
            return
        try:
            self.pool = await asyncpg.create_pool(
                self.settings.local_database_url, min_size=1, max_size=8
            )
            self.available = True
        except Exception:
            logger.exception("Failed to connect to local telemetry Postgres")
            self.available = False
            return
        self._stop.clear()
        self._flush_task = asyncio.create_task(self._flush_loop(), name="local-telemetry-flush")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._flush_task:
            self._flush_task.cancel()
            await asyncio.gather(self._flush_task, return_exceptions=True)
        await self.flush()
        if self.pool:
            await self.pool.close()

    def enqueue(self, item: QueuedItem) -> None:
        """Append a normalized/raw row to the in-memory buffer. Synchronous
        and non-blocking by design - the queue consumer calls this once per
        dequeued item, buffering happens here, actual DB I/O happens in the
        background flush loop so no packet-handling coroutine blocks on it."""
        if self._buffer_opened_at is None:
            self._buffer_opened_at = time.monotonic()
        kind = item.kind
        if kind == "athlete":
            row = item.payload
            self._buffers["athlete"].append(tuple(row.get(c) for c in ATHLETE_INSERT_COLUMNS))
        elif kind == "wind":
            row = item.payload
            self._buffers["wind"].append(tuple(row.get(c) for c in WIND_INSERT_COLUMNS))
        elif kind == "raw":
            row = item.payload
            self._buffers["raw"].append(tuple(row.get(c) for c in RAW_INSERT_COLUMNS))

    def _buffer_size(self) -> int:
        return sum(len(rows) for rows in self._buffers.values())

    def _buffer_age_ms(self) -> float:
        if self._buffer_opened_at is None:
            return 0.0
        return (time.monotonic() - self._buffer_opened_at) * 1000

    async def _flush_loop(self) -> None:
        interval_s = self.settings.telemetry_flush_interval_ms / 1000
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_s)
                return
            except TimeoutError:
                pass
            if self._buffer_size() >= self.settings.telemetry_batch_size or self._buffer_age_ms() >= self.settings.telemetry_flush_interval_ms:
                await self.flush()

    async def maybe_flush_on_size(self) -> None:
        """Called by the queue consumer after each enqueue so a burst that
        fills a batch well before the interval elapses doesn't wait for the
        timer - satisfies "batch size >= threshold OR oldest row age >=
        flush interval, whichever occurs first"."""
        if self._buffer_size() >= self.settings.telemetry_batch_size:
            await self.flush()

    async def flush(self) -> None:
        if not self.pool or self._buffer_size() == 0:
            return
        async with self._lock:
            athlete_rows, wind_rows, raw_rows = (
                self._buffers["athlete"], self._buffers["wind"], self._buffers["raw"]
            )
            if not (athlete_rows or wind_rows or raw_rows):
                return
            self._buffers = {"athlete": [], "wind": [], "raw": []}
            self._buffer_opened_at = None
            total = len(athlete_rows) + len(wind_rows) + len(raw_rows)
            start = time.monotonic()
            try:
                async with self.pool.acquire() as connection:
                    async with connection.transaction():
                        if athlete_rows:
                            await connection.executemany(
                                _insert_sql(
                                    "telemetry_athlete_readings", ATHLETE_INSERT_COLUMNS,
                                    "race_cd,team_cd,captured_at_ms,source",
                                ),
                                athlete_rows,
                            )
                        if wind_rows:
                            await connection.executemany(
                                _insert_sql(
                                    "telemetry_wind_readings", WIND_INSERT_COLUMNS,
                                    "race_cd,wind_instrument_cd,captured_at_ms,source",
                                ),
                                wind_rows,
                            )
                        if raw_rows:
                            await connection.executemany(
                                _insert_sql("raw_frames", RAW_INSERT_COLUMNS, None),
                                raw_rows,
                            )
                self.available = True
                self.metrics.batches_written += 1
                self.metrics.rows_written += total
                self.metrics.last_batch_size = total
                self.metrics.last_write_latency_ms = (time.monotonic() - start) * 1000
                self.metrics.last_write_at = datetime.now(UTC)
            except Exception:
                self.available = False
                self.metrics.write_errors += 1
                logger.exception("Local telemetry batch write failed (%d rows dropped from this batch)", total)

    # -- Retention -----------------------------------------------------

    async def purge_expired(self) -> dict[str, int]:
        """Delete rows past their configured retention window. Independent
        of Supabase and of ArchiveManager - runs off this writer's own pool
        so it works even while Supabase is down (PHASE 15)."""
        if not self.pool:
            return {}
        now = datetime.now(UTC)
        raw_cutoff = now - timedelta(days=self.settings.local_raw_retention_days)
        telemetry_cutoff_ms = int(
            (now - timedelta(days=self.settings.local_telemetry_retention_days)).timestamp() * 1000
        )
        deleted = {}
        async with self.pool.acquire() as connection:
            deleted["raw_frames"] = await connection.fetchval(
                "with d as (delete from raw_frames where received_at < $1 returning 1) select count(*) from d",
                raw_cutoff,
            )
            deleted["telemetry_athlete_readings"] = await connection.fetchval(
                "with d as (delete from telemetry_athlete_readings where captured_at_ms < $1 returning 1) select count(*) from d",
                telemetry_cutoff_ms,
            )
            deleted["telemetry_wind_readings"] = await connection.fetchval(
                "with d as (delete from telemetry_wind_readings where captured_at_ms < $1 returning 1) select count(*) from d",
                telemetry_cutoff_ms,
            )
        return deleted

    # -- Replay / history reads -----------------------------------------

    async def fetch_track(
        self,
        race_cd: str,
        team_cd: str | None = None,
        from_ms: int | None = None,
        to_ms: int | None = None,
        resolution: str = "raw",
        max_points: int = 5000,
    ) -> list[dict[str, Any]]:
        if not self.pool:
            return []
        bucket_seconds = {"raw": 0, "1s": 1, "2s": 2, "5s": 5, "10s": 10}.get(resolution, 0)
        filters = ["race_cd = $1"]
        params: list[Any] = [race_cd]
        if team_cd:
            params.append(team_cd)
            filters.append(f"team_cd = ${len(params)}")
        if from_ms is not None:
            params.append(from_ms)
            filters.append(f"captured_at_ms >= ${len(params)}")
        if to_ms is not None:
            params.append(to_ms)
            filters.append(f"captured_at_ms <= ${len(params)}")
        where = " and ".join(filters)
        params.append(max_points)
        limit_idx = len(params)

        # Includes relative_signed_degree/relative_angle_degree/
        # upwind_vmg_knots/vmc_knots - the frontend's replay chart and CSV
        # export need these (see race-dashboard.tsx exportCsv/readings),
        # and they exist on this table (archive_schema.sql), so they must
        # not be silently dropped here.
        if bucket_seconds > 0:
            query = f"""
                select distinct on (team_cd, bucket)
                    team_cd, source,
                    (captured_at_ms / ({bucket_seconds} * 1000)) as bucket,
                    captured_at_ms, sog_knots, cog_degree, latitude, longitude,
                    relative_signed_degree, relative_angle_degree, upwind_vmg_knots,
                    vmc_knots, rank, phase
                from telemetry_athlete_readings
                where {where}
                order by team_cd, bucket, captured_at_ms desc
                limit ${limit_idx}
            """
        else:
            query = f"""
                select team_cd, source, captured_at_ms, sog_knots, cog_degree,
                       latitude, longitude, relative_signed_degree, relative_angle_degree,
                       upwind_vmg_knots, vmc_knots, rank, phase
                from telemetry_athlete_readings
                where {where}
                order by captured_at_ms asc
                limit ${limit_idx}
            """
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(query, *params)
        return [dict(row) for row in rows]

    async def fetch_wind_track(
        self,
        race_cd: str,
        wind_instrument_cd: str | None = None,
        from_ms: int | None = None,
        to_ms: int | None = None,
        resolution: str = "raw",
        max_points: int = 2000,
    ) -> list[dict[str, Any]]:
        """Local-Postgres-backed wind history (PHASE 6 of the closeout
        session) - closes the last CRITICAL Supabase dependency, the live
        page's wind-trend chart, which previously queried Supabase
        `wind_readings` directly. Mirrors fetch_track's shape/resolution
        options for consistency."""
        if not self.pool:
            return []
        bucket_seconds = {"raw": 0, "1s": 1, "2s": 2, "5s": 5, "10s": 10}.get(resolution, 0)
        filters = ["race_cd = $1"]
        params: list[Any] = [race_cd]
        if wind_instrument_cd:
            params.append(wind_instrument_cd)
            filters.append(f"wind_instrument_cd = ${len(params)}")
        if from_ms is not None:
            params.append(from_ms)
            filters.append(f"captured_at_ms >= ${len(params)}")
        if to_ms is not None:
            params.append(to_ms)
            filters.append(f"captured_at_ms <= ${len(params)}")
        where = " and ".join(filters)
        params.append(max_points)
        limit_idx = len(params)

        if bucket_seconds > 0:
            query = f"""
                select distinct on (wind_instrument_cd, bucket)
                    wind_instrument_cd, source,
                    (captured_at_ms / ({bucket_seconds} * 1000)) as bucket,
                    captured_at_ms, speed_knots, direction_degree, latitude, longitude, phase
                from telemetry_wind_readings
                where {where}
                order by wind_instrument_cd, bucket, captured_at_ms desc
                limit ${limit_idx}
            """
        else:
            query = f"""
                select wind_instrument_cd, source, captured_at_ms, speed_knots,
                       direction_degree, latitude, longitude, phase
                from telemetry_wind_readings
                where {where}
                order by captured_at_ms asc
                limit ${limit_idx}
            """
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(query, *params)
        return [dict(row) for row in rows]
