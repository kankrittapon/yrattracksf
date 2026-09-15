from types import SimpleNamespace

from app.auto_arm import AutoArmMonitor
from app.config import Settings


def _settings(**overrides) -> Settings:
    base = {
        "auto_arm_enabled": True,
        "auto_arm_dry_run": False,
        "auto_arm_discovery_seconds": 120.0,
        "auto_arm_max_armed": 10,
        "auto_arm_stagger_seconds": 0.0,
    }
    base.update(overrides)
    return Settings(**base)


class FakeSailfish:
    def __init__(self, by_match: dict[str, list[dict]]) -> None:
        self.by_match = by_match

    async def discover_races(self):
        return [{"matchCd": match_cd} for match_cd in self.by_match]

    async def sync_races(self, match_cd: str):
        return self.by_match.get(match_cd, [])


class FakeCollector:
    def __init__(self, state: str = "idle") -> None:
        self.status = SimpleNamespace(state=state)
        self.arms = 0

    async def arm(self):
        self.arms += 1
        self.status.state = "armed"
        return self.status


class FakeCollectors:
    def __init__(self) -> None:
        self.collectors: dict[str, FakeCollector] = {}

    def get_or_create(self, race_cd: str) -> FakeCollector:
        return self.collectors.setdefault(race_cd, FakeCollector())


class FakeRepository:
    def __init__(self) -> None:
        self.updates: list[tuple] = []
        self.audits: list[tuple] = []

    async def update(self, table, values, filters):
        self.updates.append((table, values, filters))

    async def audit(self, actor_id, action, race_cd, reason):
        self.audits.append((actor_id, action, race_cd, reason))


def _monitor(races: list[dict], **overrides) -> AutoArmMonitor:
    sailfish = FakeSailfish({"m1": races})
    return AutoArmMonitor(_settings(**overrides), sailfish, FakeCollectors(), FakeRepository())


async def test_arms_only_live_status() -> None:
    monitor = _monitor([
        {"raceCd": "live-1", "status": "50"},
        {"raceCd": "waiting-1", "status": "10"},
        {"raceCd": "done-1", "status": "99"},
        {"raceCd": "hawkcast:abc", "status": "50"},
    ])
    await monitor.cycle_once()

    assert set(monitor.collectors.collectors) == {"live-1"}
    assert monitor.collectors.collectors["live-1"].arms == 1
    assert monitor.stats.armed_total == 1


async def test_skips_already_running_collectors() -> None:
    monitor = _monitor([{"raceCd": "live-1", "status": "50"}])
    monitor.collectors.collectors["live-1"] = FakeCollector(state="recording")
    await monitor.cycle_once()

    assert monitor.collectors.collectors["live-1"].arms == 0
    assert monitor.stats.skipped_running == 1


async def test_re_arms_terminal_collectors() -> None:
    monitor = _monitor([{"raceCd": "live-1", "status": "50"}])
    monitor.collectors.collectors["live-1"] = FakeCollector(state="completed")
    await monitor.cycle_once()

    assert monitor.collectors.collectors["live-1"].arms == 1


async def test_cap_limits_concurrent_arms() -> None:
    races = [{"raceCd": f"live-{i}", "status": "50"} for i in range(5)]
    monitor = _monitor(races, auto_arm_max_armed=2)
    await monitor.cycle_once()

    assert monitor.stats.armed_total == 2
    assert monitor.stats.skipped_capped == 3


async def test_dry_run_arms_nothing() -> None:
    monitor = _monitor([{"raceCd": "live-1", "status": "50"}], auto_arm_dry_run=True)
    await monitor.cycle_once()

    assert monitor.collectors.collectors == {}
    assert monitor.stats.dry_run_would_arm == 1
    assert monitor.repository.updates == []
    assert monitor.stats.armed_total == 0


async def test_arm_writes_enabled_and_audits() -> None:
    monitor = _monitor([{"raceCd": "live-1", "status": "50"}])
    await monitor.cycle_once()

    table, values, filters = monitor.repository.updates[0]
    assert table == "races"
    assert values["collection_enabled"] is True
    assert filters == {"race_cd": "live-1"}
    assert monitor.repository.audits[0] == (
        "auto-arm-monitor", "collector.arm", "live-1", "auto_arm_live",
    )


async def test_discovery_failure_keeps_previous_cycle_safe() -> None:
    class BrokenSailfish(FakeSailfish):
        async def discover_races(self):
            raise RuntimeError("sailfish down")

    monitor = AutoArmMonitor(
        _settings(), BrokenSailfish({}), FakeCollectors(), FakeRepository()
    )
    await monitor.cycle_once()

    assert monitor.stats.armed_total == 0
    assert monitor.collectors.collectors == {}


async def test_disabled_monitor_does_not_start() -> None:
    monitor = _monitor([{"raceCd": "live-1", "status": "50"}], auto_arm_enabled=False)
    await monitor.start()
    assert monitor._task is None
    await monitor.shutdown()
