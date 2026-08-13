from types import SimpleNamespace

from app.telemetry_pipeline import TelemetryPipeline


def _settings(**overrides):
    base = dict(
        telemetry_queue_maxsize=1000,
        telemetry_low_priority_queue_maxsize=100,
        telemetry_batch_size=200,
        telemetry_flush_interval_ms=150,
        local_database_url="",  # no real DB - local_db.start() must no-op safely
        local_raw_retention_days=14,
        local_telemetry_retention_days=30,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


async def test_local_db_start_is_a_safe_noop_without_a_configured_url() -> None:
    """If LOCAL_DATABASE_URL is unset, start() must not raise - telemetry
    ingestion (queueing) still works, only persistence is unavailable."""
    pipeline = TelemetryPipeline(_settings())

    await pipeline.local_db.start()

    assert pipeline.local_db.available is False
    assert pipeline.local_db.pool is None


def test_ingest_never_touches_supabase_or_live_publisher_directly() -> None:
    """PHASE 3/13.2: normalized readings must be accepted and queued
    independent of Supabase/live_sync state - ingest_athlete does not await
    anything Supabase-related, so a Supabase outage cannot block it."""
    pipeline = TelemetryPipeline(_settings())
    assert pipeline.live_publisher is None  # not bound yet - must not matter

    accepted = pipeline.ingest_athlete({
        "race_cd": "race-1", "team_cd": "team-1", "captured_at_ms": 1000,
        "received_at_ms": 1000, "source": "sailfish",
    })

    assert accepted is True
    assert pipeline.metrics.packets_total == 1
    assert pipeline.queue.high_metrics.enqueued_total == 1


def test_raw_frames_use_low_priority_queue() -> None:
    pipeline = TelemetryPipeline(_settings())

    pipeline.ingest_raw("race-1", "sailfish", None, "recording", {"raw": True})

    assert pipeline.queue.low_metrics.enqueued_total == 1
    assert pipeline.queue.high_metrics.enqueued_total == 0


def test_dropped_packets_are_counted_when_queue_full() -> None:
    pipeline = TelemetryPipeline(_settings(telemetry_queue_maxsize=1))
    pipeline.ingest_athlete({"race_cd": "r", "team_cd": "t", "captured_at_ms": 1})

    accepted = pipeline.ingest_athlete({"race_cd": "r", "team_cd": "t2", "captured_at_ms": 2})

    assert accepted is False
    assert pipeline.metrics.dropped_normalized_total == 1


def test_status_reports_queue_and_local_db_and_live_publisher() -> None:
    pipeline = TelemetryPipeline(_settings())

    status = pipeline.status()

    assert "queue" in status
    assert "local_db" in status
    assert status["live_publisher"] is None
