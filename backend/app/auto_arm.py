"""Automatic arming of live-race collectors (old-system refactor).

Replaces manual POST /collectors/{race}/arm (and the old auto-arm-on-sync
side effect, which is removed): a single background monitor discovers open
SailFish races and arms exactly those with live status (50). Waiting (10),
finished (99), and HawkCast-namespaced races are never touched.

Safety properties:
- Disabled by default (AUTO_ARM_ENABLED=false); dry-run mode
  (AUTO_ARM_DRY_RUN=true) only logs what it WOULD arm.
- Staggered arming (AUTO_ARM_STAGGER_SECONDS between arms) plus a cap
  (AUTO_ARM_MAX_ARMED concurrent non-terminal collectors) so a 25-race
  match day cannot thundering-herd SailFish or the local pipeline.
- Arming is idempotent server-side (RaceCollector.arm() returns the
  existing status when already running) and every arm is audited with
  actor "auto-arm-monitor", same as manual arms.
- Auto-stop is NOT reimplemented here: status 99 already disables
  collection and schedules history import inside the collector itself.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from time import time
from typing import Any

from .config import Settings
from .local_metadata import LocalRepository
from .sailfish import SailfishClient

logger = logging.getLogger(__name__)

# SailFish race status that means "live" - the only status this monitor
# ever arms. Mirrors collector.SAILFISH_RECORDING_STATUS without importing
# the collector package (main.py owns the CollectorManager wiring).
LIVE_STATUS = "50"

HAWKCAST_PREFIX = "hawkcast:"

# Collector states that are already "owned" - anything else (idle /
# completed / error) is free to arm.
RUNNING_STATES = {"armed", "waiting_for_start", "recording", "finishing"}

def _collector_state(collector: Any) -> str:
    try:
        state = collector.status.state
        return str(getattr(state, "value", state))
    except Exception:
        return "unknown"


ACTOR = "auto-arm-monitor"


@dataclass
class AutoArmStats:
    discoveries: int = 0
    candidates_seen: int = 0
    armed_total: int = 0
    skipped_running: int = 0
    skipped_capped: int = 0
    dry_run_would_arm: int = 0
    errors: int = 0
    last_cycle_at: float | None = None
    last_error: str | None = None


class AutoArmMonitor:
    """Discover live races and arm their collectors, staggered and capped."""

    def __init__(
        self,
        settings: Settings,
        sailfish: SailfishClient,
        collectors: Any,
        repository: LocalRepository,
    ) -> None:
        self.settings = settings
        self.sailfish = sailfish
        self.collectors = collectors
        self.repository = repository
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self.stats = AutoArmStats()

    async def start(self) -> None:
        if not self.settings.auto_arm_enabled:
            return
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="auto-arm-monitor")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.cycle_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Auto-arm cycle failed")
                self.stats.errors += 1
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=self.settings.auto_arm_discovery_seconds,
                )
            except TimeoutError:
                pass

    def _running_count(self) -> int:
        count = 0
        for collector in self.collectors.collectors.values():
            if _collector_state(collector) in RUNNING_STATES:
                count += 1
        return count

    def _is_running(self, race_cd: str) -> bool:
        collector = self.collectors.collectors.get(race_cd)
        if collector is None:
            return False
        return _collector_state(collector) in RUNNING_STATES

    async def cycle_once(self) -> None:
        live_codes = await self._discover_live()
        self.stats.discoveries += 1
        self.stats.candidates_seen = len(live_codes)
        self.stats.last_cycle_at = time()
        for race_cd in sorted(live_codes):
            if self._stop.is_set():
                return
            if self._is_running(race_cd):
                self.stats.skipped_running += 1
                continue
            if self.settings.auto_arm_dry_run:
                self.stats.dry_run_would_arm += 1
                logger.info("Auto-arm dry-run: would arm live race %s", race_cd)
                continue
            if self._running_count() >= self.settings.auto_arm_max_armed:
                self.stats.skipped_capped += 1
                logger.warning(
                    "Auto-arm capped at %d, skipping live race %s",
                    self.settings.auto_arm_max_armed, race_cd,
                )
                continue
            await self._arm(race_cd)
            await asyncio.sleep(self.settings.auto_arm_stagger_seconds)

    async def _discover_live(self) -> set[str]:
        """Return race_cds with live status, via the admin open-race lists."""
        live: set[str] = set()
        try:
            matches = await self.sailfish.discover_races()
        except Exception as exc:
            logger.warning("Auto-arm discovery failed (matches): %s", exc)
            return live
        for match in matches:
            match_cd = str(match.get("matchCd") or "")
            if not match_cd:
                continue
            try:
                races = await self.sailfish.sync_races(match_cd)
            except Exception as exc:
                logger.warning("Auto-arm discovery failed (match %s): %s", match_cd, exc)
                continue
            for race in races:
                race_cd = str(race.get("raceCd") or "")
                if not race_cd or race_cd.startswith(HAWKCAST_PREFIX):
                    continue
                if str(race.get("status") or "") == LIVE_STATUS:
                    live.add(race_cd)
        return live

    async def _arm(self, race_cd: str) -> None:
        # Mirrors main._arm_race (update + audit + arm) with this monitor
        # as the actor, so manual and automatic arms stay distinguishable
        # in the audit trail.
        try:
            collector = self.collectors.get_or_create(race_cd)
            await self.repository.update(
                "races",
                {"collection_enabled": True, "tracked_at": datetime.now(UTC).isoformat()},
                {"race_cd": race_cd},
            )
            await self.repository.audit(ACTOR, "collector.arm", race_cd, "auto_arm_live")
            await collector.arm()
            self.stats.armed_total += 1
            logger.info("Auto-arm: armed live race %s", race_cd)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Auto-arm failed for %s: %s", race_cd, exc)
            self.stats.errors += 1
            self.stats.last_error = str(exc) or type(exc).__name__
