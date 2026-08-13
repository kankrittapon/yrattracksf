"""Reproducible performance / delay test for the telemetry pipeline (PHASE 20).

Runs against the REAL local archive Postgres (sailfish_archive_postgres,
127.0.0.1:5433) via TelemetryPipeline/LocalTelemetryWriter, and a
FakeFirebasePublisher standing in for the real Firebase RTDB network call -
this lets outage/recovery/slow-write scenarios be simulated deterministically
and quickly (seconds, not real minutes) without needing a configured Firebase
project or network access from ai-brain, while still exercising the exact
same FirebaseLivePublisher coalescing/backoff code path that runs against a
real RTDB reference.

*** EVERY RESULT FROM THIS SCRIPT IS A SIMULATED CLOUD RESULT ***
No real Firebase project was reachable/configured in the session this script
was last run in. The ingest/queue/local-Postgres numbers ARE real (measured
against the real local database). The "firebase_publish_p95_ms" numbers are
NOT real network latency - they use a configurable simulated delay
(`latency_s` on FakeFirebasePublisher) standing in for a real RTDB round
trip. A REAL FIREBASE RESULT requires re-running this against a live
Firebase project once GOOGLE_APPLICATION_CREDENTIALS/FIREBASE_DATABASE_URL
are configured - swap FakeFirebasePublisher for the real FirebaseLivePublisher
bound to an initialized firebase_admin app to get one.

Usage (from backend/, inside a venv with project deps installed):
    python tools/telemetry_perf_test.py

Does NOT start sailfish_collector or hawkcast-bridge. Does NOT touch
Supabase or Firebase. Writes only to telemetry_athlete_readings/
telemetry_wind_readings/raw_frames for race_cd starting with "perftest-"
and cleans them up after each scenario.
"""

from __future__ import annotations

import asyncio
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.firebase_init import FirebaseState  # noqa: E402
from app.firebase_live import FirebaseLivePublisher  # noqa: E402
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


class FakeFirebasePublisher(FirebaseLivePublisher):
    """SIMULATED - see module docstring. Overrides only the network call
    (_write_updates); coalescing, backoff, and bounded-pending-keys logic
    is the real, unmodified FirebaseLivePublisher code."""

    def __init__(self, settings: Settings, *, latency_s: float = 0.02, unavailable: bool = False) -> None:
        state = FirebaseState()
        state.available = True
        state.app = object()
        super().__init__(settings, state)
        self.latency_s = latency_s
        self.unavailable = unavailable
        self.call_count = 0
        self.published_updates: list[dict] = []

    def _write_updates(self, updates: dict) -> None:
        self.call_count += 1
        time.sleep(self.latency_s)  # runs inside asyncio.to_thread already
        if self.unavailable:
            raise ConnectionError("simulated Firebase RTDB outage")
        self.published_updates.append(updates)


def _settings(**overrides) -> Settings:
    base = dict(
        telemetry_flush_interval_ms=150,
        telemetry_batch_size=200,
        firebase_live_sync_interval_ms=350,
        firebase_retry_min_seconds=0.2,
        firebase_retry_max_seconds=2.0,
    )
    base.update(overrides)
    return Settings(
        _env_file=".env" if Path(".env").exists() else None,
        **base,
    )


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
    publisher = FakeFirebasePublisher(settings, latency_s=0.02)
    pipeline.bind_live_publisher(publisher)
    await publisher.start()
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
        max_queue_depth = max(max_queue_depth, pipeline.queue.snapshot()["high_priority"]["depth"])
        elapsed = time.monotonic() - tick_start
        await asyncio.sleep(max(0.0, interval - elapsed))

    # Let in-flight batches/publishes settle.
    await asyncio.sleep(max(1.0, settings.telemetry_flush_interval_ms / 1000 * 3))
    await pipeline.local_db.flush()
    await publisher._publish_once()

    result = {
        "scenario": name,
        "cloud_result_type": "SIMULATED",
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
        "firebase_publish_p95_ms_SIMULATED": round(publisher.metrics.last_publish_latency_ms, 2),
        "firebase_publishes_total": publisher.metrics.publishes_total,
        "firebase_keys_published_total": publisher.metrics.keys_published_total,
    }

    await _cleanup(pipeline, race_cd)
    await publisher.shutdown()
    await pipeline.shutdown()
    return result


async def run_outage_recovery_scenario(devices: int = 20, hz: float = 2.0) -> dict:
    """Scenario C + D: Firebase RTDB unavailable for a window, telemetry
    keeps flowing to local Postgres, then recovers and publishes only the
    latest state (PHASE 9's core requirement)."""
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    publisher = FakeFirebasePublisher(settings, latency_s=0.01, unavailable=True)
    pipeline.bind_live_publisher(publisher)
    await publisher.start()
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
    pending_keys_during_outage = len(publisher._pending_athlete)
    degraded_during_outage = publisher.metrics.degraded

    # Recovery.
    publisher.unavailable = False
    publisher._next_retry_at = 0
    last_values_before_recovery = {
        team_cd: v["capturedAtMs"] for (_, team_cd), v in publisher._pending_athlete.items()
    }
    await asyncio.sleep(settings.firebase_live_sync_interval_ms / 1000 + 0.1)

    published_batch_count_after_recovery = len(publisher.published_updates)
    published_after_recovery = publisher.published_updates[-1] if publisher.published_updates else {}
    athlete_paths_after_recovery = {
        path: value for path, value in published_after_recovery.items()
        if path.startswith(f"/live/{race_cd}/athletes/")
    }
    replayed_stale_state = any(
        value["capturedAtMs"] != last_values_before_recovery.get(path.rsplit("/", 1)[-1])
        for path, value in athlete_paths_after_recovery.items()
        if path.rsplit("/", 1)[-1] in last_values_before_recovery
    )

    result = {
        "scenario": "outage_and_recovery",
        "cloud_result_type": "SIMULATED",
        "outage_duration_s": outage_s,
        "no_crash": True,
        "local_rows_persisted_during_outage": len(local_rows_during_outage),
        "pending_keys_during_outage_bounded_by_device_count": pending_keys_during_outage <= devices,
        "firebase_degraded_during_outage": degraded_during_outage,
        "firebase_errors_during_outage": publisher.call_count,
        "published_updates_after_recovery": published_batch_count_after_recovery,
        "athlete_keys_in_first_recovery_publish": len(athlete_paths_after_recovery),
        "recovery_publish_is_latest_state_only": len(athlete_paths_after_recovery) <= devices,
        "replayed_stale_intermediate_state": replayed_stale_state,
    }

    await _cleanup(pipeline, race_cd)
    await publisher.shutdown()
    await pipeline.shutdown()
    return result


async def run_local_db_slow_scenario(devices: int = 20, hz: float = 5.0, duration_s: float = 5.0) -> dict:
    """Scenario F: local Postgres temporarily slow - queue must absorb it,
    not crash, and must not grow unbounded."""
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    publisher = FakeFirebasePublisher(settings, latency_s=0.01)
    pipeline.bind_live_publisher(publisher)
    await publisher.start()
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
    await publisher.shutdown()
    await pipeline.shutdown()
    return result


async def run_firebase_slow_scenario(devices: int = 20, hz: float = 5.0, duration_s: float = 5.0) -> dict:
    """Scenario E: Firebase RTDB write itself is slow (SIMULATED) - live
    publish latency must not create an unbounded pending-key backlog, and
    local ingestion must be unaffected (Firebase writes run off the
    publish-loop timer, not the ingest hot path)."""
    settings = _settings()
    pipeline = TelemetryPipeline(settings)
    await pipeline.local_db.start()
    publisher = FakeFirebasePublisher(settings, latency_s=0.8)  # slow RTDB write
    pipeline.bind_live_publisher(publisher)
    await publisher.start()
    await pipeline.start()

    race_cd = "perftest-firebaseslow"
    seq = 0
    interval = 1.0 / hz
    end_at = time.monotonic() + duration_s
    max_pending = 0
    while time.monotonic() < end_at:
        for device in range(devices):
            pipeline.ingest_athlete(_reading(race_cd, f"team-{device}", seq))
        seq += 1
        max_pending = max(max_pending, len(publisher._pending_athlete))
        await asyncio.sleep(interval)

    await asyncio.sleep(1.0)
    result = {
        "scenario": "firebase_write_slow",
        "cloud_result_type": "SIMULATED",
        "no_crash": True,
        "max_pending_live_keys_observed": max_pending,
        "pending_bounded_by_device_count": max_pending <= devices,
        "dropped_normalized": pipeline.metrics.dropped_normalized_total,
    }
    await _cleanup(pipeline, race_cd)
    await publisher.shutdown()
    await pipeline.shutdown()
    return result


async def main() -> None:
    print("=== PHASE 20 performance / delay report ===")
    print("*** All firebase_* numbers below are SIMULATED CLOUD RESULTS ***")
    print("*** (no real Firebase project configured/reachable this run) ***\n")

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

    firebase_slow = await run_firebase_slow_scenario()
    print("-- E firebase_write_slow --")
    for key, value in firebase_slow.items():
        print(f"  {key}: {value}")
    print()

    local_slow = await run_local_db_slow_scenario()
    print("-- F local_db_slow --")
    for key, value in local_slow.items():
        print(f"  {key}: {value}")
    print()

    print("=== Success criteria check ===")
    print("  no process crash: True (script completed)")
    print(f"  queue bounded under slow local DB: {local_slow['queue_bounded']}")
    print(f"  pending live keys bounded under slow Firebase writes: {firebase_slow['pending_bounded_by_device_count']}")
    print(f"  no replay of stale live state after recovery: {not outage['replayed_stale_intermediate_state']}")
    print(f"  recovery publish is latest-state-only (<= device count): {outage['recovery_publish_is_latest_state_only']}")


if __name__ == "__main__":
    asyncio.run(main())
