from types import SimpleNamespace

from app.firebase_init import FirebaseState
from app.firebase_live import FirebaseLivePublisher


def _settings(**overrides):
    base = dict(
        firebase_live_sync_interval_ms=50,
        firebase_retry_min_seconds=0.01,
        firebase_retry_max_seconds=0.05,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _available_state() -> FirebaseState:
    state = FirebaseState()
    state.available = True
    state.app = object()
    return state


def _reading(team_cd: str, captured_at_ms: int, **overrides) -> dict:
    row = {
        "race_cd": "race-1", "team_cd": team_cd, "device_cd": "dev-1",
        "source": "sailfish", "captured_at_ms": captured_at_ms,
        "sog_knots": 5.0, "cog_degree": 90.0, "latitude": 13.0, "longitude": 100.0,
        "rank": 1,
    }
    row.update(overrides)
    return row


def _wind_reading(instrument_cd: str, captured_at_ms: int) -> dict:
    return {
        "race_cd": "race-1", "wind_instrument_cd": instrument_cd,
        "captured_at_ms": captured_at_ms, "speed_knots": 12.0,
        "direction_degree": 200.0, "latitude": 13.1, "longitude": 100.1,
    }


class RecordingPublisher(FirebaseLivePublisher):
    """Overrides the actual RTDB network call with an in-memory record, so
    tests exercise real coalescing/backoff logic without a live Firebase
    project - SIMULATED, not a real Firebase round-trip."""

    def __init__(self, *args, fail_times: int = 0, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fail_times = fail_times
        self.calls: list[dict] = []

    def _write_updates(self, updates: dict) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("simulated firebase outage")
        self.calls.append(updates)


def test_unavailable_firebase_does_not_attempt_writes_but_keeps_coalescing() -> None:
    """PHASE 19.2: local telemetry/coalescing must continue when Firebase
    was never configured - update() and status() must not raise."""
    state = FirebaseState()  # never initialized -> available False
    publisher = RecordingPublisher(_settings(), state)

    publisher.update(_reading("team-1", 1_000))
    import asyncio
    asyncio.run(publisher._publish_once())

    assert publisher.calls == []
    assert publisher.status()["firebase_available"] is False
    assert len(publisher._pending_athlete) == 1  # still bounded, still coalescing


async def test_one_multi_location_update_call_covers_all_pending_keys() -> None:
    """PHASE 19.5: many athletes/wind instruments in one tick must produce
    ONE update() call with multiple paths, not one call per entity."""
    publisher = RecordingPublisher(_settings(), _available_state())

    for i in range(10):
        publisher.update(_reading(f"team-{i}", 1_000))
    publisher.update_wind(_wind_reading("wind-1", 1_000))

    await publisher._publish_once()

    assert len(publisher.calls) == 1
    paths = publisher.calls[0]
    assert len(paths) == 12  # 10 athletes + 1 wind + 1 raceStatus
    assert "/live/race-1/athletes/team-0" in paths
    assert "/live/race-1/wind/wind-1" in paths
    assert "/raceStatus/race-1" in paths
    assert paths["/raceStatus/race-1"]["athleteCount"] == 10


async def test_coalesces_multiple_updates_into_one_entry_per_key() -> None:
    publisher = RecordingPublisher(_settings(), _available_state())

    for i in range(10):
        publisher.update(_reading("team-1", 1_000 + i))

    await publisher._publish_once()

    published = publisher.calls[0]
    assert published["/live/race-1/athletes/team-1"]["capturedAtMs"] == 1_009


async def test_live_tree_stays_bounded_by_key_count_not_packet_count() -> None:
    publisher = RecordingPublisher(_settings(), _available_state())

    for team in range(37):
        for _ in range(5):
            publisher.update(_reading(f"team-{team}", 1_000))

    await publisher._publish_once()

    athlete_paths = [p for p in publisher.calls[0] if p.startswith("/live/race-1/athletes/")]
    assert len(athlete_paths) == 37


async def test_recovery_publishes_latest_state_only_no_stale_replay() -> None:
    """PHASE 19.3/9: after an outage, only the newest state per key is sent
    on recovery - never a backlog of intermediate positions."""
    publisher = RecordingPublisher(_settings(), _available_state(), fail_times=1)

    publisher.update(_reading("team-1", 1_000))
    await publisher._publish_once()  # fails, re-queued
    assert publisher.status()["degraded"] is True
    assert publisher.calls == []

    publisher._next_retry_at = 0  # force retry immediately
    publisher.update(_reading("team-1", 2_000))  # newer value arrives during outage
    await publisher._publish_once()

    assert len(publisher.calls) == 1
    published = publisher.calls[0]
    assert len(published) == 2  # one athlete key + raceStatus, not a backlog
    assert published["/live/race-1/athletes/team-1"]["capturedAtMs"] == 2_000
    assert publisher.status()["degraded"] is False
