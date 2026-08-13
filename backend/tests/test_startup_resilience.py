from types import SimpleNamespace

import pytest

from app.main import HealthState, _bootstrap_active_collectors


class FailingRepository:
    async def select(self, table, *, columns="*", filters=None, order=None, limit=None):
        raise RuntimeError("connection refused")


class WorkingRepository:
    def __init__(self, races: list[dict]) -> None:
        self.races = races

    async def select(self, table, *, columns="*", filters=None, order=None, limit=None):
        return self.races


class FakeCollector:
    def __init__(self) -> None:
        self.armed = False

    async def arm(self):
        self.armed = True


class FakeCollectorManager:
    def __init__(self) -> None:
        self.collectors: dict[str, FakeCollector] = {}

    def get_or_create(self, race_cd: str) -> FakeCollector:
        return self.collectors.setdefault(race_cd, FakeCollector())


def _fake_app(local_repository) -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(
            local_repository=local_repository,
            collectors=FakeCollectorManager(),
            health=HealthState(),
        )
    )


async def test_local_metadata_unavailable_during_startup_does_not_raise() -> None:
    """PHASE 1/6/10: this is the exact failure mode from the original audit -
    a metadata-store outage during startup bootstrap must not propagate as
    an exception. The backend must be able to keep starting even if Local
    PostgreSQL's pool hasn't finished connecting yet."""
    app = _fake_app(FailingRepository())

    result = await _bootstrap_active_collectors(app)

    assert result is False
    assert app.state.health.local_metadata_available is False
    assert app.state.health.local_metadata_last_error is not None


async def test_local_metadata_available_arms_active_races() -> None:
    app = _fake_app(WorkingRepository([{"race_cd": "race-1"}, {"race_cd": "race-2"}]))

    result = await _bootstrap_active_collectors(app)

    assert result is True
    assert app.state.health.local_metadata_available is True
    assert set(app.state.collectors.collectors) == {"race-1", "race-2"}
    assert all(c.armed for c in app.state.collectors.collectors.values())


async def test_health_state_available_before_any_activity_defaults_true() -> None:
    health = HealthState()
    assert health.local_metadata_available is True


async def test_health_state_falls_back_to_exception_type_when_message_empty() -> None:
    """Regression: some exceptions (e.g. a bare TimeoutError) stringify to
    "" - /health/status must still show something diagnostic, not a blank
    field, or an operator has no idea what actually failed."""
    health = HealthState()

    health.record_local_metadata_error(TimeoutError())

    assert health.local_metadata_last_error == "TimeoutError"


async def test_health_state_reflects_most_recent_event() -> None:
    health = HealthState()
    health.record_local_metadata_error(RuntimeError("down"))
    assert health.local_metadata_available is False

    health.record_local_metadata_success()
    assert health.local_metadata_available is True

    health.record_local_metadata_error(RuntimeError("down again"))
    assert health.local_metadata_available is False
