from types import SimpleNamespace

from app.tracker import TrackerMonitor, signal_status


def test_signal_status_thresholds() -> None:
    now = 1_000_000
    assert signal_status(None, now, 15, 60) == "offline"
    assert signal_status(now - 5_000, now, 15, 60) == "online"
    assert signal_status(now - 30_000, now, 15, 60) == "stale"
    assert signal_status(now - 90_000, now, 15, 60) == "offline"
    assert signal_status(now + 5_000, now, 15, 60) == "online"


class FakeRepository:
    """Serves a fixed set of public matches/classes/races and records
    which race_cds TrackerMonitor actually tried to poll via SailFish."""

    def __init__(self, races: list[dict]) -> None:
        self._races = races
        self.upserted: dict[str, list[dict]] = {}

    async def select(self, table, *, columns="*", filters=None, order=None, limit=None):
        if table == "matches":
            return [{"match_cd": "m1"}]
        if table == "race_classes":
            return [{"level_cd": "c1", "match_cd": "m1"}]
        if table == "races":
            return self._races
        return []

    async def upsert(self, table, rows, on_conflict):
        self.upserted.setdefault(table, []).extend(rows)

    async def upsert_batches(self, table, rows, on_conflict):
        await self.upsert(table, rows, on_conflict)


class FakeSailfishClient:
    def __init__(self) -> None:
        self.polled_race_cds: list[str] = []

    async def get_snapshot(self, race_cd: str, now_ms: int) -> dict:
        self.polled_race_cds.append(race_cd)
        return {"teamList": []}


async def test_hawkcast_race_never_polled_via_sailfish_get_snapshot() -> None:
    """Regression (2026-08-14): HawkCast races share the SailFish
    status='50' placeholder and were being swept into TrackerMonitor's
    SailFish-specific poll, producing a caught-but-logged API error every
    cycle for a race SailFish has never heard of."""
    races = [
        {"race_cd": "hawkcast:2951", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "50"},
    ]
    sailfish = FakeSailfishClient()
    monitor = TrackerMonitor(SimpleNamespace(tracker_online_seconds=15, tracker_stale_seconds=60), sailfish, FakeRepository(races))

    await monitor.poll_once()

    assert sailfish.polled_race_cds == []


async def test_sailfish_race_still_polled_normally() -> None:
    races = [
        {"race_cd": "sf-race-1", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "50"},
    ]
    sailfish = FakeSailfishClient()
    monitor = TrackerMonitor(SimpleNamespace(tracker_online_seconds=15, tracker_stale_seconds=60), sailfish, FakeRepository(races))

    await monitor.poll_once()

    assert sailfish.polled_race_cds == ["sf-race-1"]


async def test_mixed_sailfish_and_hawkcast_races_only_polls_sailfish_ones() -> None:
    races = [
        {"race_cd": "sf-race-1", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "50"},
        {"race_cd": "hawkcast:2951", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "50"},
        {"race_cd": "sf-race-2", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "10"},
        {"race_cd": "hawkcast:2954", "match_cd": "m1", "level_cd": "c1", "sailfish_status": "50"},
    ]
    sailfish = FakeSailfishClient()
    monitor = TrackerMonitor(SimpleNamespace(tracker_online_seconds=15, tracker_stale_seconds=60), sailfish, FakeRepository(races))

    await monitor.poll_once()

    assert sorted(sailfish.polled_race_cds) == ["sf-race-1", "sf-race-2"]
