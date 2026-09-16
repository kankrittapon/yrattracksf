"""Public (unauthenticated) race catalog/metadata - Local PostgreSQL only.

Replaces the legacy Supabase RPCs (`get_public_race_catalog`,
`get_public_race`, `get_public_race_wind`, `get_public_wind_history`,
live branch of `get_public_athlete_history`) that the public frontend
called directly against Supabase - broken outright once the Supabase
project was decommissioned (`net::ERR_NAME_NOT_RESOLVED`).

Target architecture for the public runtime (no Supabase anywhere):

    Public Frontend
       |
    Public FastAPI endpoints (this module)  -> Local PostgreSQL metadata
       |
    Live telemetry:      Firebase RTDB, read directly by the browser,
                          gated by an explicit /publicRaces/{raceId} flag
                          this module keeps in sync (see PublicVisibilitySync)
    Finished/replay:      /public/archive/athlete-history (app/main.py),
                          already Local-PostgreSQL-backed from a prior
                          session - unchanged by this module.

Visibility semantics are ported from the final Supabase RPC versions
(supabase/migrations/202607290012_race_archived_at.sql) with one
intentional simplification: live telemetry (current athlete positions,
current wind) is no longer embedded in the race-metadata payload - the
old RPC's live branch existed only because Supabase was the sole state
store; now that live state lives in Firebase RTDB, embedding it here
would just be a stale snapshot. The browser reads /live/{raceId} directly
once it knows (via public_mode == "live" from the catalog) that a race is
public and live.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from firebase_admin import db as firebase_db

from .firebase_init import FirebaseState
from .local_metadata import LocalRepository

logger = logging.getLogger(__name__)

CACHE_MISS = object()


class TTLCache:
    """Tiny bounded in-memory TTL cache for public read responses.

    This, not the rate limiter, is the real protection for
    /public/catalog and /public/race under concurrent anonymous traffic:
    the ingress path (Cloudflare Tunnel; previously Tailscale Funnel - see
    security.py's _global_key docstring for why anonymous requests are
    still keyed globally rather than per-IP) may collapse distinct
    browsers onto one address, so N concurrent viewers polling the same
    race collapse into N requests to this process but, with a short TTL
    here, only one real Postgres query per TTL window - the rate limiter
    is just a last-resort circuit breaker on top of this.

    Bounded size with FIFO eviction (oldest key dropped first) - fine for
    this use case (a handful of distinct catalog/race/history keys at any
    time, never unbounded user-controlled keys beyond race_cd/team_cd
    combinations that are themselves bounded by how many races/teams
    exist). Only ever stores the final, already-visibility-checked
    response (including a cached "not visible" None/empty result) - never
    raw unfiltered data, so there is no path to leak a private race
    through the cache.
    """

    def __init__(self, ttl_seconds: float, max_size: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_size = max_size
        self._store: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any:
        entry = self._store.get(key)
        if entry is None:
            return CACHE_MISS
        expires_at, value = entry
        if time.monotonic() > expires_at:
            del self._store[key]
            return CACHE_MISS
        return value

    def set(self, key: Any, value: Any) -> None:
        if key not in self._store and len(self._store) >= self.max_size:
            oldest_key = next(iter(self._store))
            del self._store[oldest_key]
        self._store[key] = (time.monotonic() + self.ttl_seconds, value)


# Applied at the HTTP-endpoint layer (app/main.py), not inside
# get_public_catalog/get_public_race themselves, so those functions stay
# pure and immediately-consistent for direct callers/tests. Catalog and
# race metadata change slowly (admin toggles, status polling) - a few
# seconds of staleness is an acceptable trade for turning N concurrent
# anonymous pollers into ~1 real Postgres query per TTL window.
CATALOG_CACHE_TTL_SECONDS = 5.0
RACE_CACHE_TTL_SECONDS = 5.0
catalog_cache = TTLCache(ttl_seconds=CATALOG_CACHE_TTL_SECONDS, max_size=4)
race_cache = TTLCache(ttl_seconds=RACE_CACHE_TTL_SECONDS, max_size=256)

# Archived history is immutable once history_imported_at/archived_at is
# set (a finished race's readings never change), so a much longer TTL is
# safe and meaningfully cuts Postgres load for a popular finished race.
ARCHIVE_HISTORY_CACHE_TTL_SECONDS = 300.0
archive_history_cache = TTLCache(ttl_seconds=ARCHIVE_HISTORY_CACHE_TTL_SECONDS, max_size=512)

_LIVE_STATUSES = ("10", "50")
_FINISHED_STATUS = "99"


async def _public_matches_and_classes(
    repo: LocalRepository,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    matches = await repo.select("matches", filters={"is_public": "eq.true"})
    matches_by_cd = {str(m["match_cd"]): m for m in matches}
    if not matches_by_cd:
        return {}, {}
    classes = await repo.select("race_classes", filters={"match_cd": f"in.({','.join(matches_by_cd)})"})
    classes_by_cd = {str(c["level_cd"]): c for c in classes}
    return matches_by_cd, classes_by_cd


async def get_public_catalog(repo: LocalRepository) -> list[dict[str, Any]]:
    """Ports get_public_race_catalog (202607290012): for each public match,
    a class is eligible in 'live' mode while public_live_enabled and a race
    is in status 10/50, OR (as a "waiting for the next round" placeholder)
    the most recently finished race in that match+class when no 10/50 race
    exists yet for it; eligible in 'history' mode while public_history_enabled
    and a finished race has been archived (history_imported_at or
    archived_at set)."""
    matches_by_cd, classes_by_cd = await _public_matches_and_classes(repo)
    if not matches_by_cd:
        return []

    races = await repo.select("races", filters={"match_cd": f"in.({','.join(matches_by_cd)})"})

    catalog: list[dict[str, Any]] = []
    finished_by_match_class: dict[tuple[str, str], list[dict[str, Any]]] = {}
    has_live_or_waiting: set[tuple[str, str]] = set()

    for race in races:
        match_cd = str(race.get("match_cd") or "")
        level_cd = str(race.get("level_cd") or "")
        match = matches_by_cd.get(match_cd)
        race_class = classes_by_cd.get(level_cd)
        if not match or not race_class:
            continue
        status = str(race.get("sailfish_status") or "")
        key = (match_cd, level_cd)

        if status in _LIVE_STATUSES:
            has_live_or_waiting.add(key)
            if race_class.get("public_live_enabled"):
                catalog.append(_catalog_row(match, race_class, race, "live"))
        elif status == _FINISHED_STATUS:
            finished_by_match_class.setdefault(key, []).append(race)

    for key, finished_races in finished_by_match_class.items():
        match_cd, level_cd = key
        match = matches_by_cd[match_cd]
        race_class = classes_by_cd[level_cd]
        if race_class.get("public_live_enabled") and key not in has_live_or_waiting:
            newest = max(
                finished_races,
                key=lambda r: (r.get("end_at") or "", r.get("updated_at") or ""),
            )
            catalog.append(_catalog_row(match, race_class, newest, "live"))
        if race_class.get("public_history_enabled"):
            for race in finished_races:
                if race.get("history_imported_at") or race.get("archived_at"):
                    catalog.append(_catalog_row(match, race_class, race, "history"))

    def _sort_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            str(row["match_starts_at"] or ""),
            str(row["class_name"] or ""),
            str(row["start_at"] or ""),
            str(row["rounds"] or ""),
        )

    catalog.sort(key=_sort_key, reverse=True)
    for row in catalog:
        del row["match_starts_at"]
    return catalog


def _catalog_row(match: dict, race_class: dict, race: dict, public_mode: str) -> dict[str, Any]:
    return {
        "match_cd": match["match_cd"],
        "match_name": match.get("name"),
        "match_starts_at": match.get("starts_at"),
        "level_cd": race_class["level_cd"],
        "class_name": race_class.get("name"),
        "race_cd": race["race_cd"],
        "race_name": race.get("name"),
        "rounds": race.get("rounds"),
        "sailfish_status": race.get("sailfish_status"),
        "public_mode": public_mode,
        "start_at": race.get("start_at"),
        "end_at": race.get("end_at"),
        "history_imported_at": race.get("history_imported_at"),
        "archived_at": race.get("archived_at"),
    }


async def _public_visible_race(repo: LocalRepository, race_cd: str) -> tuple[dict, dict, dict] | None:
    """Returns (race, match, race_class) if this race passes the same
    visibility test get_public_race_catalog/get_public_race used, else
    None. Shared by get_public_race and PublicVisibilitySync."""
    races = await repo.select("races", filters={"race_cd": f"eq.{race_cd}"}, limit=1)
    if not races:
        return None
    race = races[0]
    matches = await repo.select("matches", filters={"match_cd": f"eq.{race['match_cd']}"}, limit=1)
    if not matches or not matches[0].get("is_public"):
        return None
    classes = await repo.select("race_classes", filters={"level_cd": f"eq.{race['level_cd']}"}, limit=1)
    if not classes:
        return None
    match, race_class = matches[0], classes[0]
    status = str(race.get("sailfish_status") or "")
    visible = (
        (status in _LIVE_STATUSES and race_class.get("public_live_enabled"))
        or (
            status == _FINISHED_STATUS
            and (
                race_class.get("public_live_enabled")
                or (
                    race_class.get("public_history_enabled")
                    and (race.get("history_imported_at") or race.get("archived_at"))
                )
            )
        )
    )
    if not visible:
        return None
    return race, match, race_class


async def get_public_race(repo: LocalRepository, race_cd: str) -> dict[str, Any] | None:
    """Ports get_public_race's metadata (not live-telemetry) fields. Live
    athlete/wind state is intentionally NOT embedded here - see module
    docstring; the frontend reads /live/{race_cd} from Firebase RTDB
    directly once it knows (public_mode == 'live') this race qualifies."""
    resolved = await _public_visible_race(repo, race_cd)
    if not resolved:
        return None
    race, match, race_class = resolved
    status = str(race.get("sailfish_status") or "")

    tracker_status = None
    if status in _LIVE_STATUSES:
        rows = await repo.select("race_tracker_status", filters={"race_cd": f"eq.{race_cd}"}, limit=1)
        if rows:
            tracker_status = {"track_open": bool(rows[0].get("track_open"))}

    teams = await repo.select(
        "teams", filters={"race_cd": f"eq.{race_cd}"}, order="sail_no.asc", limit=500
    )
    athletes = [
        {
            "team_cd": t["team_cd"],
            "team_name": t.get("team_name"),
            "sail_no": t.get("sail_no"),
            "nationality": t.get("nationality"),
        }
        for t in teams
    ]

    return {
        "race": {
            "race_cd": race["race_cd"],
            "match_cd": race["match_cd"],
            "match_name": match.get("name"),
            "level_cd": race["level_cd"],
            "class_name": race_class.get("name"),
            "race_name": race.get("name"),
            "rounds": race.get("rounds"),
            "status": status,
            "start_at": race.get("start_at"),
            "end_at": race.get("end_at"),
            "archived_at": race.get("archived_at"),
        },
        "tracker_status": tracker_status,
        "athletes": athletes,
    }


class PublicVisibilitySync:
    """Keeps Firebase RTDB's /publicRaces/{raceId} flags in sync with Local
    PostgreSQL visibility state, so the RTDB security rule (which can only
    see RTDB data, never query Postgres directly) can gate anonymous reads
    of /live/{raceId} on "is this race genuinely public+live right now"
    without ever granting a blanket anonymous-read rule.

    Runs as a lightweight periodic poll (same pattern as ArchiveManager/
    TrackerMonitor/HistoryImportManager's scheduler) rather than being
    wired into every place that could change visibility (admin toggles,
    status transitions, sync) - simpler and just as correct, since the
    flag only needs to be eventually consistent within one poll interval.
    """

    def __init__(self, repository: LocalRepository, firebase_state: FirebaseState, interval_seconds: float = 15.0) -> None:
        self.repository = repository
        self.firebase_state = firebase_state
        self.interval_seconds = interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if not self.repository.enabled or (self._task and not self._task.done()):
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="public-visibility-sync")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Public visibility sync cycle failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                pass

    async def sync_once(self) -> None:
        if not self.firebase_state.available:
            return
        catalog = await get_public_catalog(self.repository)
        currently_public_live = {row["race_cd"] for row in catalog if row["public_mode"] == "live"}

        previously_flagged = await asyncio.to_thread(_list_flagged_races, self.firebase_state.app)
        to_set_true = currently_public_live - previously_flagged
        to_clear = previously_flagged - currently_public_live
        if not to_set_true and not to_clear:
            return
        updates: dict[str, Any] = {race_cd: True for race_cd in to_set_true}
        updates.update({race_cd: None for race_cd in to_clear})
        await asyncio.to_thread(_apply_public_race_flags, self.firebase_state.app, updates)


def _list_flagged_races(app) -> set[str]:
    snapshot = firebase_db.reference("/publicRaces", app=app).get() or {}
    return {race_cd for race_cd, value in snapshot.items() if value is True}


def _apply_public_race_flags(app, updates: dict[str, Any]) -> None:
    firebase_db.reference("/publicRaces", app=app).update(updates)
