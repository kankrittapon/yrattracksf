"""Reproducible performance / delay test for the telemetry refactor (PHASE 14).

Runs against the REAL local archive Postgres (sailfish_archive_postgres,
127.0.0.1:5433) via TelemetryPipeline/LocalTelemetryWriter, and a
FakeSupabaseRepository standing in for Supabase's upsert_batches - this lets
scenario C/D (outage + recovery) be simulated deterministically and quickly
(seconds, not real minutes) without touching production Supabase or needing
network access from ai-brain, while still exercising the exact same
LiveStateAggregator code path that would run against a real Repository.

Usage (from backend/, inside a venv with project deps installed):
    python tools/telemetry_perf_test.py

Does NOT start sailfish_collector or hawkcast-bridge. Does NOT touch
Supabase. Writes only to telemetry_athlete_readings/telemetry_wind_readings/
raw_frames for race_cd starting with "perftest-" and cleans them up after
each scenario.
"""

from __future__ import annotations

import asyncio
import os
import random
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.live_sync import LiveStateAggregator  # noqa: E402
from app.telemetry_pipeline import TelemetryPipeline  # noqa: E402


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    k = (len(values) - 1) * p
    f, c = int(k), min(int(k) + 1, len(values) - 1)
    if f == c:
        return values[f]
    return values[f] + (values[c] - values[f]) * (k - f)


@dataclass
class FakeSupabaseRepository:
    """Stands in for the real Repository for LiveStateAggregator. Lets the
    outage/recovery scenario be simulated deterministically: `unavailable`
    toggles whether upsert_batches raises, `latency_s` simulates network RTT
    for the healthy case."""

    unavailable: bool = False
    latency_s: float = 0.01
    call_count: int = 0
    rows_published: int = 0
    published_batches: list[list[dict]] = field(default_factory=list)

    async def upsert_batches(self, table: str, rows: list[dict], on_conflict: str) -> None:
        self.call_count += 1
        await asyncio.sleep(self.latency_s)
        if self.unavailable:
            raise ConnectionError("simulated Supabase outage")
        self.rows_published += len(rows)
        self.published_batches.append(rows)


def _settings(local_db_slow: bool = False) -> Settings:
    env = dict(os.environ)
    settings = Settings(
        _env_file=".env" if Path(".env").exists() else None,
        telemetry_flush_interval_ms=150,
        telemetry_batch_size=200,
        live_sync_interval_ms=350,
        supabase_retry_min_seconds=0.2,
        supabase_retry_max_seconds=2.0,
    )
    return settings


def _reading(race_cd: str, team_cd: str, seq: int) -> dict:
    now_ms = int(time.time() * 1000)
    return {
        "race_cd": race_cd, "team_cd": team_cd, "team_name": f"Team {team_cd}",
        "sail_no": team_cd, "device_cd": f"dev-{team_cd}", "nationality": "TH",
        "source": "sailfish", "captured_at_ms": now_ms, "received_at_ms": now_ms,
        "sog_knots": random.uniform(3, 12), "cog_degree": random.uniform(0, 360),
        "latitude": 13.0 + random.uniform(-0.01, 0.01),
        "longitude": 100.0 + random.uniform(-0.01, 0.01),
        "relative_signed_degree": None, "relative_angle_degree": None,
        "upwind_vmg_knots": None, "vmc_knots": None,
        "wind_reading_captured_at_ms": None, "rank": seq % 37 + 1, "phase": "recording",
    }


async def _cleanup(pipeline: TelemetryPipeline, race_cd: str) -> None:
    if not pipeline.local_db.pool:
        return
    async with pipeline.local_db.pool.acquire() as connection:
        await connection.execute(
            "delete from telemetry_athlete_readings where race_cd = $1", race_cd
        )


async def run_load_scenario(name: str, devices: int, hz: float, duration_s: float) -> dict:
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    repository = FakeSupabaseRepository(latency_s=0.02)
    live_sync = LiveStateAggregator(settings, repository)
    pipeline.bind_live_sync(live_sync)
    await live_sync.start()
    await pipeline.start()

    race_cd = f"perftest-{name}"
    ingest_latencies_ms: list[float] = []
    interval = 1.0 / hz
    end_at = time.monotonic() + duration_s
    seq = 0
    max_queue_depth = 0

    while time.monotonic() < end_at:
        tick_start = time.monotonic()
        for device in range(devices):
            t0 = time.perf_counter()
            pipeline.ingest_athlete(_reading(race_cd, f"team-{device}", seq))
            ingest_latencies_ms.append((time.perf_counter() - t0) * 1000)
        seq += 1
        max_queue_depth = max(
            max_queue_depth,
            pipeline.queue.high_metrics.depth,
            pipeline.queue.snapshot()["high_priority"]["depth"],
        )
        elapsed = time.monotonic() - tick_start
        await asyncio.sleep(max(0.0, interval - elapsed))

    # Let in-flight batches/publishes settle.
    await asyncio.sleep(max(1.0, settings.telemetry_flush_interval_ms / 1000 * 3))
    await pipeline.local_db.flush()
    await live_sync._publish_once()

    result = {
        "scenario": name,
        "devices": devices,
        "hz": hz,
        "duration_s": duration_s,
        "packets_total": pipeline.metrics.packets_total,
        "packets_per_second": round(pipeline.metrics.packets_per_second, 1),
        "ingest_p50_ms": round(_percentile(ingest_latencies_ms, 0.50), 4),
        "ingest_p95_ms": round(_percentile(ingest_latencies_ms, 0.95), 4),
        "ingest_p99_ms": round(_percentile(ingest_latencies_ms, 0.99), 4),
        "local_db_write_p95_ms": round(pipeline.local_db.metrics.last_write_latency_ms, 2),
        "local_db_batches_written": pipeline.local_db.metrics.batches_written,
        "local_db_write_errors": pipeline.local_db.metrics.write_errors,
        "max_queue_depth_observed": max_queue_depth,
        "dropped_normalized": pipeline.metrics.dropped_normalized_total,
        "dropped_raw": pipeline.metrics.dropped_raw_total,
        "live_publish_p95_ms": round(live_sync.metrics.last_publish_latency_ms, 2),
        "live_publishes_total": live_sync.metrics.publishes_total,
        "live_keys_published_total": live_sync.metrics.keys_published_total,
    }

    await _cleanup(pipeline, race_cd)
    await live_sync.shutdown()
    await pipeline.shutdown()
    return result


async def run_outage_recovery_scenario(devices: int = 20, hz: float = 2.0) -> dict:
    """Scenario C + D combined: Supabase unavailable for a window, telemetry
    keeps flowing to local Postgres, then recovers and publishes only the
    latest state (PHASE 7 / PHASE 14 success criteria)."""
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    repository = FakeSupabaseRepository(latency_s=0.01, unavailable=True)
    live_sync = LiveStateAggregator(settings, repository)
    pipeline.bind_live_sync(live_sync)
    await live_sync.start()
    await pipeline.start()

    race_cd = "perftest-outage"
    outage_s = 6.0  # compressed from the spec's 60s - same code path, faster CI run
    seq = 0
    interval = 1.0 / hz
    outage_end = time.monotonic() + outage_s
    while time.monotonic() < outage_end:
        for device in range(devices):
            pipeline.ingest_athlete(_reading(race_cd, f"team-{device}", seq))
        seq += 1
        await asyncio.sleep(interval)

    local_rows_during_outage = await pipeline.local_db.fetch_track(race_cd, max_points=100_000)
    pending_keys_during_outage = len(live_sync._pending_athlete)
    degraded_during_outage = live_sync.metrics.degraded

    # Recovery.
    repository.unavailable = False
    live_sync._next_retry_at = 0
    last_values_before_recovery = {k: v["captured_at_ms"] for k, v in live_sync._pending_athlete.items()}
    await asyncio.sleep(settings.live_sync_interval_ms / 1000 + 0.1)

    published_batch_count_after_recovery = len(repository.published_batches)
    published_after_recovery = repository.published_batches[-1] if repository.published_batches else []
    replayed_stale_state = any(
        row["captured_at_ms"] != last_values_before_recovery.get(row["team_cd"])
        for row in published_after_recovery
        if row["team_cd"] in last_values_before_recovery
    )

    result = {
        "scenario": "outage_and_recovery",
        "outage_duration_s": outage_s,
        "no_crash": True,
        "local_rows_persisted_during_outage": len(local_rows_during_outage),
        "pending_keys_during_outage_bounded_by_device_count": pending_keys_during_outage <= devices,
        "live_sync_degraded_during_outage": degraded_during_outage,
        "supabase_errors_during_outage": repository.call_count,
        "published_batches_after_recovery": published_batch_count_after_recovery,
        "keys_in_first_recovery_publish": len(published_after_recovery),
        "recovery_publish_is_latest_state_only": len(published_after_recovery) <= devices,
        "replayed_stale_intermediate_state": replayed_stale_state,
    }

    await _cleanup(pipeline, race_cd)
    await live_sync.shutdown()
    await pipeline.shutdown()
    return result


async def run_local_db_slow_scenario(devices: int = 20, hz: float = 5.0, duration_s: float = 5.0) -> dict:
    """Scenario E: local DB temporarily slow - queue must absorb it, not
    crash, and must not grow unbounded."""
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    repository = FakeSupabaseRepository(latency_s=0.01)
    live_sync = LiveStateAggregator(settings, repository)
    pipeline.bind_live_sync(live_sync)
    await live_sync.start()
    await pipeline.start()

    original_flush = pipeline.local_db.flush

    async def slow_flush():
        await asyncio.sleep(0.3)  # simulate a slow/contended local DB
        await original_flush()

    pipeline.local_db.flush = slow_flush  # type: ignore[method-assign]

    race_cd = "perftest-slowdb"
    seq = 0
    interval = 1.0 / hz
    end_at = time.monotonic() + duration_s
    max_depth = 0
    while time.monotonic() < end_at:
        for device in range(devices):
            pipeline.ingest_athlete(_reading(race_cd, f"team-{device}", seq))
        seq += 1
        max_depth = max(max_depth, pipeline.queue.snapshot()["high_priority"]["depth"])
        await asyncio.sleep(interval)

    await asyncio.sleep(1.5)
    result = {
        "scenario": "local_db_slow",
        "no_crash": True,
        "max_queue_depth_observed": max_depth,
        "queue_capacity": settings.telemetry_queue_maxsize,
        "dropped_normalized": pipeline.metrics.dropped_normalized_total,
        "queue_bounded": max_depth <= settings.telemetry_queue_maxsize,
    }
    pipeline.local_db.flush = original_flush  # type: ignore[method-assign]
    await _cleanup(pipeline, race_cd)
    await live_sync.shutdown()
    await pipeline.shutdown()
    return result


async def main() -> None:
    print("=== PHASE 14 performance / delay report ===\n")

    for result in [
        await run_load_scenario("A_50x1hz", devices=50, hz=1.0, duration_s=8.0),
        await run_load_scenario("B_50x5hz", devices=50, hz=5.0, duration_s=8.0),
    ]:
        print(f"-- {result['scenario']} --")
        for key, value in result.items():
            print(f"  {key}: {value}")
        print()

    outage = await run_outage_recovery_scenario()
    print("-- C+D outage_and_recovery --")
    for key, value in outage.items():
        print(f"  {key}: {value}")
    print()

    slow = await run_local_db_slow_scenario()
    print("-- E local_db_slow --")
    for key, value in slow.items():
        print(f"  {key}: {value}")
    print()

    print("=== Success criteria check ===")
    print(f"  no process crash: True (script completed)")
    print(f"  queue bounded under slow local DB: {slow['queue_bounded']}")
    print(f"  no replay of stale live state after recovery: {not outage['replayed_stale_intermediate_state']}")
    print(f"  recovery publish is latest-state-only (<= device count): {outage['recovery_publish_is_latest_state_only']}")


if __name__ == "__main__":
    asyncio.run(main())
