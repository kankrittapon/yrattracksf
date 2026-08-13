from types import SimpleNamespace

from app.live_sync import LiveStateAggregator


def _settings(**overrides):
    base = dict(
        live_sync_interval_ms=50,
        supabase_retry_min_seconds=0.01,
        supabase_retry_max_seconds=0.05,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class RecordingRepository:
    def __init__(self, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.calls: list[list[dict]] = []

    async def upsert_batches(self, table: str, rows: list[dict], on_conflict: str) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("supabase unavailable")
        self.calls.append(rows)


def _reading(team_cd: str, captured_at_ms: int, **overrides) -> dict:
    row = {
        "race_cd": "race-1",
        "team_cd": team_cd,
        "team_name": "Team",
        "sail_no": "TH1",
        "device_cd": "dev-1",
        "nationality": "TH",
        "source": "sailfish",
        "captured_at_ms": captured_at_ms,
        "sog_knots": 5.0,
        "cog_degree": 90.0,
        "latitude": 13.0,
        "longitude": 100.0,
        "rank": 1,
        "phase": "recording",
    }
    row.update(overrides)
    return row


async def test_coalesces_multiple_updates_into_one_publish_per_key() -> None:
    """PHASE 5/6: ten packets for the same boat between publish ticks must
    produce one row, not ten - the table must not grow with packet count."""
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    for i in range(10):
        aggregator.update(_reading("team-1", 1_000 + i))

    await aggregator._publish_once()

    assert len(repository.calls) == 1
    published = repository.calls[0]
    assert len(published) == 1
    assert published[0]["captured_at_ms"] == 1_009  # newest value wins


async def test_live_table_stays_bounded_by_key_count_not_packet_count() -> None:
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    for team in range(37):
        for _ in range(5):
            aggregator.update(_reading(f"team-{team}", 1_000))

    await aggregator._publish_once()

    assert len(repository.calls[0]) == 37


async def test_publish_failure_keeps_only_latest_state_no_stale_replay() -> None:
    """PHASE 7: after a Supabase outage, only the newest state per key is
    sent on recovery - never a backlog of every intermediate position."""
    repository = RecordingRepository(fail_times=1)
    aggregator = LiveStateAggregator(_settings(), repository)

    aggregator.update(_reading("team-1", 1_000))
    await aggregator._publish_once()  # fails, re-queued
    assert aggregator.metrics.degraded is True
    assert repository.calls == []

    # A newer position arrives while "down" - must win over the stale one.
    aggregator._next_retry_at = 0  # force retry to proceed immediately
    aggregator.update(_reading("team-1", 2_000))
    await aggregator._publish_once()

    assert len(repository.calls) == 1
    assert len(repository.calls[0]) == 1
    assert repository.calls[0][0]["captured_at_ms"] == 2_000
    assert aggregator.metrics.degraded is False


async def test_status_reports_degraded_state_for_health_endpoint() -> None:
    repository = RecordingRepository(fail_times=99)
    aggregator = LiveStateAggregator(_settings(), repository)
    aggregator.update(_reading("team-1", 1_000))

    await aggregator._publish_once()

    status = aggregator.status()
    assert status["degraded"] is True
    assert status["supabase_errors_total"] == 1
