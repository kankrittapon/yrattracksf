"""HawkCast race lifecycle (waiting/live/finished) via a silence timeout.

HawkCast exposes no explicit lifecycle state anywhere in its payload -
confirmed by inspecting real captured production data
(hawkcast-bridge-v2.1/data/hawkcast-bridge.jsonl) across every message
type the bridge/extension observes: `gps`, `ranking`, `event_snapshot`,
`heat_discovered`, `connection`, `event_poll`. None carry a race/heat
status field; `ranking[].status` and `ranking[].is_goal` were always
empty-string/false across the entire real sample. Packet silence is the
only observable signal HawkCast gives us.

This is therefore a deliberate, documented timeout-based fallback (per
the investigation requirement: do not guess lifecycle from silence alone
unless there is genuinely no explicit state - there isn't here) rather
than reusing SailFish's numeric status codes for a reason that doesn't
apply to HawkCast: `app/hawkcast.py` still writes sailfish_status="50"
on every ingested reading (kept as-is, since races/sailfish_status is a
shared column every other query already filters on), and this monitor
is the only thing that ever moves a HawkCast race to "99" (finished).

Deliberately does NOT set archived_at/history_imported_at: HawkCast
telemetry lives in the same telemetry_athlete_readings/
telemetry_wind_readings tables SailFish's live path uses (see
app/telemetry_pipeline.py), not the cold athlete_readings/wind_readings
archive tables the SailFish history-import flow populates. Those two
fields specifically mean "moved to the archive tables" - setting them for
HawkCast would be factually wrong about where the data lives. Practical
effect: a finished HawkCast race's track/replay stays reachable via the
same authenticated /api/races/{race_cd}/track and /replay endpoints
(which query telemetry_* directly, unconditional on status) but does not
yet appear in the public catalog's "history" bucket, which requires one
of those two fields (app/public.py::get_public_catalog) - a known,
documented follow-up, not implemented here since it would require
deciding whether/how to move or dual-read HawkCast data through the
archive-table path, which is a larger design question than this fix.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from .config import Settings
from .local_metadata import LocalRepository

logger = logging.getLogger(__name__)

_FINISHED_STATUS = "99"


class HawkcastLifecycleMonitor:
    def __init__(self, settings: Settings, repository: LocalRepository) -> None:
        self.settings = settings
        self.repository = repository
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if not self.repository.enabled or (self._task and not self._task.done()):
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="hawkcast-lifecycle-monitor")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.sweep_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("HawkCast lifecycle sweep failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(), timeout=self.settings.hawkcast_lifecycle_poll_seconds
                )
            except TimeoutError:
                pass

    async def sweep_once(self) -> list[str]:
        """Marks any hawkcast:* race whose most recent ingest is older
        than hawkcast_finish_timeout_seconds as finished. Returns the list
        of race_cds transitioned this sweep (empty list normally)."""
        cutoff = datetime.now(UTC) - timedelta(seconds=self.settings.hawkcast_finish_timeout_seconds)
        # LocalRepository's filter DSL has no LIKE/prefix operator (see
        # app/local_metadata.py::_parse_filter) - the races table is small
        # (control-plane metadata, not telemetry), so filtering the
        # hawkcast: prefix in Python here is simpler and safer than adding
        # a new filter operator to shared infrastructure for one caller.
        candidates = await self.repository.select(
            "races",
            columns="race_cd,updated_at",
            filters={"sailfish_status": "neq.99", "updated_at": f"lt.{cutoff.isoformat()}"},
        )
        transitioned: list[str] = []
        for race in candidates:
            race_cd = str(race["race_cd"])
            if not race_cd.startswith("hawkcast:"):
                continue
            await self.repository.update(
                "races",
                {"sailfish_status": _FINISHED_STATUS, "updated_at": datetime.now(UTC).isoformat()},
                {"race_cd": race_cd},
            )
            transitioned.append(race_cd)
            logger.info(
                "HawkCast race %s marked finished - no ingest for >%.0fs",
                race_cd, self.settings.hawkcast_finish_timeout_seconds,
            )
        return transitioned
