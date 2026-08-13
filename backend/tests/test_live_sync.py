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
        self.calls: list[tuple[str, list[dict]]] = []

    async def upsert_batches(self, table: str, rows: list[dict], on_conflict: str) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("supabase unavailable")
        self.calls.append((table, rows))


def _athlete_calls(repository: RecordingRepository) -> list[list[dict]]:
    return [rows for table, rows in repository.calls if table == "live_athlete_state"]


def _wind_calls(repository: RecordingRepository) -> list[list[dict]]:
    return [rows for table, rows in repository.calls if table == "live_wind_state"]


def _reading(team_cd: str, captured_at_ms: int, **overrides) -> dict:
    row = {
        "race_cd": "race-1",
        "team_cd": team_cd,
        "team_name": "Team",  # present on the source row, but must NOT be
        "sail_no": "TH1",     # forwarded to Supabase - live_athlete_state
        "source": "sailfish", # has no such columns (see live_sync.py).
        "captured_at_ms": captured_at_ms,
        "sog_knots": 5.0,
        "cog_degree": 90.0,
        "latitude": 13.0,
        "longitude": 100.0,
        "relative_signed_degree": 12.5,
        "relative_angle_degree": 12.5,
        "upwind_vmg_knots": 4.8,
        "vmc_knots": 4.9,
    }
    row.update(overrides)
    return row


def _wind_reading(instrument_cd: str, captured_at_ms: int, **overrides) -> dict:
    row = {
        "race_cd": "race-1",
        "wind_instrument_cd": instrument_cd,
        "captured_at_ms": captured_at_ms,
        "speed_knots": 12.0,
        "direction_degree": 200.0,
        "latitude": 13.1,
        "longitude": 100.1,
    }
    row.update(overrides)
    return row


ATHLETE_SCHEMA_COLUMNS = {
    "race_cd", "team_cd", "captured_at_ms", "sog_knots", "cog_degree",
    "latitude", "longitude", "relative_signed_degree", "relative_angle_degree",
    "upwind_vmg_knots", "vmc_knots", "updated_at",
}
WIND_SCHEMA_COLUMNS = {
    "race_cd", "wind_instrument_cd", "captured_at_ms", "speed_knots",
    "direction_degree", "latitude", "longitude", "updated_at",
}


async def test_athlete_publish_payload_matches_actual_supabase_schema() -> None:
    """Regression: live_athlete_state has no team_name/sail_no/source/rank/
    phase columns and a NOT NULL reading_id FK the app can't satisfy anymore
    - sending extra/missing columns would fail against real Supabase. This
    was never caught because Supabase was down for the whole session that
    introduced live_sync.py."""
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    aggregator.update(_reading("team-1", 1_000))
    await aggregator._publish_once()

    published = _athlete_calls(repository)[0][0]
    assert set(published.keys()) == ATHLETE_SCHEMA_COLUMNS
    assert "reading_id" not in published
    assert "team_name" not in published


async def test_wind_publish_payload_matches_actual_supabase_schema() -> None:
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    aggregator.update_wind(_wind_reading("wind-1", 1_000))
    await aggregator._publish_once()

    published = _wind_calls(repository)[0][0]
    assert set(published.keys()) == WIND_SCHEMA_COLUMNS


async def test_coalesces_multiple_updates_into_one_publish_per_key() -> None:
    """PHASE 5/6: ten packets for the same boat between publish ticks must
    produce one row, not ten - the table must not grow with packet count."""
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    for i in range(10):
        aggregator.update(_reading("team-1", 1_000 + i))

    await aggregator._publish_once()

    published = _athlete_calls(repository)
    assert len(published) == 1
    assert len(published[0]) == 1
    assert published[0][0]["captured_at_ms"] == 1_009  # newest value wins


async def test_athlete_and_wind_publish_independently_in_one_tick() -> None:
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    aggregator.update(_reading("team-1", 1_000))
    aggregator.update_wind(_wind_reading("wind-1", 1_000))
    await aggregator._publish_once()

    assert len(_athlete_calls(repository)) == 1
    assert len(_wind_calls(repository)) == 1


async def test_live_table_stays_bounded_by_key_count_not_packet_count() -> None:
    repository = RecordingRepository()
    aggregator = LiveStateAggregator(_settings(), repository)

    for team in range(37):
        for _ in range(5):
            aggregator.update(_reading(f"team-{team}", 1_000))

    await aggregator._publish_once()

    assert len(_athlete_calls(repository)[0]) == 37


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

    published = _athlete_calls(repository)
    assert len(published) == 1
    assert len(published[0]) == 1
    assert published[0][0]["captured_at_ms"] == 2_000
    assert aggregator.metrics.degraded is False


async def test_status_reports_degraded_state_for_health_endpoint() -> None:
    repository = RecordingRepository(fail_times=99)
    aggregator = LiveStateAggregator(_settings(), repository)
    aggregator.update(_reading("team-1", 1_000))

    await aggregator._publish_once()

    status = aggregator.status()
    assert status["degraded"] is True
    assert status["supabase_errors_total"] == 1
