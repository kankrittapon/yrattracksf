"""Coverage for the HawkCast silence-timeout lifecycle fallback (2026-08-14).

HawkCast exposes no explicit waiting/live/finished state anywhere in its
payload - confirmed by inspecting real captured production telemetry
across every message type. This is a deliberate, documented
timeout-based fallback, not a guess.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.hawkcast_lifecycle import HawkcastLifecycleMonitor


class FakeRepository:
    def __init__(self, races: list[dict]) -> None:
        self.enabled = True
        self._races = races
        self.updated: list[tuple[str, dict, dict]] = []

    async def select(self, table, *, columns="*", filters=None, order=None, limit=None):
        assert table == "races"
        cutoff_expr = (filters or {}).get("updated_at", "")
        cutoff = cutoff_expr.removeprefix("lt.")
        return [
            r for r in self._races
            if r["sailfish_status"] != "99" and r["updated_at"] < cutoff
        ]

    async def update(self, table, values, filters):
        self.updated.append((table, values, filters))
        race_cd = filters["race_cd"]
        for r in self._races:
            if r["race_cd"] == race_cd:
                r.update(values)


def _settings(timeout_seconds: float = 300.0) -> SimpleNamespace:
    return SimpleNamespace(hawkcast_finish_timeout_seconds=timeout_seconds, hawkcast_lifecycle_poll_seconds=60.0)


async def test_stale_hawkcast_race_marked_finished() -> None:
    stale_at = (datetime.now(UTC) - timedelta(seconds=600)).isoformat()
    repo = FakeRepository([{"race_cd": "hawkcast:2951", "sailfish_status": "50", "updated_at": stale_at}])
    monitor = HawkcastLifecycleMonitor(_settings(timeout_seconds=300), repo)

    transitioned = await monitor.sweep_once()

    assert transitioned == ["hawkcast:2951"]
    assert repo.updated[0][1]["sailfish_status"] == "99"


async def test_recently_active_hawkcast_race_not_touched() -> None:
    fresh_at = datetime.now(UTC).isoformat()
    repo = FakeRepository([{"race_cd": "hawkcast:2954", "sailfish_status": "50", "updated_at": fresh_at}])
    monitor = HawkcastLifecycleMonitor(_settings(timeout_seconds=300), repo)

    transitioned = await monitor.sweep_once()

    assert transitioned == []
    assert repo.updated == []


async def test_sailfish_races_never_touched_by_hawkcast_monitor() -> None:
    """The stale-races query is shared (races table has no source column
    to filter in SQL) - the Python-side prefix check must exclude every
    non-hawkcast race, no matter how stale."""
    stale_at = (datetime.now(UTC) - timedelta(seconds=99999)).isoformat()
    repo = FakeRepository([
        {"race_cd": "sailfish-race-1", "sailfish_status": "50", "updated_at": stale_at},
        {"race_cd": "hawkcast:2951", "sailfish_status": "50", "updated_at": stale_at},
    ])
    monitor = HawkcastLifecycleMonitor(_settings(timeout_seconds=300), repo)

    transitioned = await monitor.sweep_once()

    assert transitioned == ["hawkcast:2951"]
    assert all(r["race_cd"] != "sailfish-race-1" for r in [u[2] for u in repo.updated])


async def test_already_finished_hawkcast_race_not_reprocessed() -> None:
    stale_at = (datetime.now(UTC) - timedelta(seconds=600)).isoformat()
    repo = FakeRepository([{"race_cd": "hawkcast:2951", "sailfish_status": "99", "updated_at": stale_at}])
    monitor = HawkcastLifecycleMonitor(_settings(timeout_seconds=300), repo)

    transitioned = await monitor.sweep_once()

    assert transitioned == []
