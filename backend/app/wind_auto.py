"""Automatic wind-buoy publisher for the wind-frontend system.

Reads SailFish snapshots directly (no arm, no collection_enabled, no local
DB dependency), watches each race's wind instrument (roll_type == "main"),
and POSTs wind direction/speed to the Google Apps Script doPost() endpoint,
which appends rows to the raw sheet. Payload shape is parity with the
SailFish Wind Tracker extension (Thai direction string, knots, boat class).

Independent from the legacy collector/arm pipeline: this module never
touches CollectorManager, Firebase, or Supabase. Disabled by default
(WIND_AUTO_ENABLED=false); enable only after the Apps Script doPost() side
is deployed and WIND_AUTO_EXEC_URL/WIND_AUTO_INGEST_TOKEN are set.
"""

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from time import time
from typing import Any

import httpx

from .config import Settings
from .decoder import normalize_wind
from .sailfish import SailfishClient

logger = logging.getLogger(__name__)

# Thai compass names, parity with the extension's dirs array:
# index = round(degree / 45) % 8.
TH_DIRECTIONS = [
    "เหนือ (N)",
    "ตะวันออกเฉียงเหนือ (NE)",
    "ตะวันออก (E)",
    "ตะวันออกเฉียงใต้ (SE)",
    "ใต้ (S)",
    "ตะวันตกเฉียงใต้ (SW)",
    "ตะวันตก (W)",
    "ตะวันตกเฉียงเหนือ (NW)",
]

# Canonical boat classes - must match the sheet's BOAT_CLASSES exactly
# (case-sensitive; the class sheets filter E = '<value>'). setup.gs owns
# this list; the alias map below only normalizes free-text level/race
# names INTO these values.
CANONICAL_BOAT_CLASSES = (
    "ILCA4",
    "ILCA6",
    "ILCA7",
    "Optimist",
    "420",
    "470",
    "29er",
    "RS:X",
    "Windsurf",
    "อื่นๆ",
)

# Normalized (upper, spaces removed) free-text -> canonical class.
_BOAT_CLASS_ALIASES = {
    "ILCA4": "ILCA4",
    "ILCA6": "ILCA6",
    "ILCA7": "ILCA7",
    "OPTIMIST": "Optimist",
    "OPTIMISTNEW": "Optimist",
    "OPTINEW": "Optimist",
    "420": "420",
    "470": "470",
    "29ER": "29er",
    "29ERXX": "29er",
    "RS:X": "RS:X",
    "RSX": "RS:X",
    "WINDSURF": "Windsurf",
    "WINDSURFING": "Windsurf",
}

# Snapshot statuses worth watching (10=waiting, 50=live). 99=finished is
# excluded - the freshness gate below would drop it anyway, this is just
# a prefilter to avoid snapshotting dead races every cycle.
WATCH_STATUSES = {"10", "50"}

# HawkCast races are namespaced and have no SailFish snapshot - same guard
# as TrackerMonitor.
HAWKCAST_PREFIX = "hawkcast:"


def format_degree_th(degree: float) -> str:
    """Format a wind-from degree like the extension: '{TH} ({deg}°)'.

    The sheet's REGEX extracts the trailing number, so the parenthesized
    degree at the end is load-bearing - keep it.
    """
    name = TH_DIRECTIONS[int(round(degree / 45.0)) % 8]
    return f"{name} ({degree:g}°)"


def normalize_boat_class(*candidates: Any) -> str:
    """Map free-text level/race names to a canonical sheet class.

    Tries each candidate in order (level name first, race name fallback).
    Matching is case/space-insensitive; anything unrecognized falls back
    to 'อื่นๆ' rather than dropping the reading.
    """
    for candidate in candidates:
        if not candidate:
            continue
        key = str(candidate).upper().replace(" ", "").replace("-", "")
        if key in _BOAT_CLASS_ALIASES:
            return _BOAT_CLASS_ALIASES[key]
        if key in CANONICAL_BOAT_CLASSES:
            return key
    return "อื่นๆ"


def format_event(match_name: Any, race_name: Any, rounds: Any) -> str:
    """Build the event label, parity with the extension (commas removed)."""
    parts = [str(part).strip() for part in (match_name, race_name) if part]
    label = " ".join(parts)
    if rounds not in (None, ""):
        label = f"{label} R{rounds}".strip()
    return label.replace(",", " ") or "SailFish Race"


def smoothed_speed(state: "_RaceState", speed: float, now: float, window_seconds: float) -> float:
    """Rolling average of raw instantaneous speed readings over `window_seconds`.

    SailFish's own compass widget displays a damped/averaged reading (its
    exact formula isn't reverse-engineered), while the raw REST snapshot is
    a single instantaneous sample that jumps around a lot in light wind.
    Averaging our own recent samples won't match their number exactly, but
    keeps posted values from swinging wildly between two 3s-apart polls.
    """
    state.speed_samples.append((now, speed))
    cutoff = now - window_seconds
    while state.speed_samples and state.speed_samples[0][0] < cutoff:
        state.speed_samples.popleft()
    total = sum(value for _, value in state.speed_samples)
    return total / len(state.speed_samples)


def pick_main_instrument(instruments: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefer the roll_type == 'main' instrument, else the first one."""
    if not instruments:
        return None
    for instrument in instruments:
        if str(instrument.get("rollType") or "").lower() == "main":
            return instrument
    return instruments[0]


@dataclass
class _RaceState:
    active: bool = False
    last_captured_at_ms: int | None = None
    last_post_at: float = 0.0
    last_degree: float | None = None
    last_speed: float | None = None
    speed_samples: deque[tuple[float, float]] = field(default_factory=deque)


@dataclass
class WindAutoStats:
    races_watched: int = 0
    races_active: int = 0
    posts_ok: int = 0
    posts_rejected: int = 0
    errors: int = 0
    last_post_ok_at: float | None = None
    last_error: str | None = None
    discoveries: int = 0


class WindAutoPublisher:
    """Poll SailFish wind instruments and POST readings to Apps Script."""

    def __init__(self, settings: Settings, sailfish: SailfishClient) -> None:
        self.settings = settings
        self.sailfish = sailfish
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._http: httpx.AsyncClient | None = None
        self._states: dict[str, _RaceState] = {}
        self._candidates: dict[str, dict[str, Any]] = {}
        self._last_discovery_at: float = 0.0
        self._warned_no_url = False
        self.stats = WindAutoStats()
        self._post_semaphore = asyncio.Semaphore(4)

    async def start(self) -> None:
        if not self.settings.wind_auto_enabled:
            return
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.wind_auto_timeout_seconds),
            follow_redirects=True,
        )
        self._task = asyncio.create_task(self._run(), name="wind-auto")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._http:
            await self._http.aclose()
            self._http = None

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.cycle_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Wind auto cycle failed")
                self.stats.errors += 1
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=self.settings.wind_auto_poll_seconds,
                )
            except TimeoutError:
                pass

    async def cycle_once(self) -> None:
        now = time()
        if now - self._last_discovery_at >= self.settings.wind_auto_discovery_seconds:
            await self._discover()
            self._last_discovery_at = time()
        if not self._candidates:
            return
        self.stats.races_watched = len(self._candidates)
        await asyncio.gather(*(
            self._poll_race(race_cd) for race_cd in self._candidates
        ))
        self.stats.races_active = sum(
            state.active for state in self._states.values()
        )

    async def _discover(self) -> None:
        """Refresh the candidate race list via the admin open-race lists.

        Independent from the local DB/arm pipeline: uses SailFish's own
        match + open-race endpoints. Failures keep the previous candidate
        set so one bad discovery never stops publishing.
        """
        try:
            matches = await self.sailfish.discover_races()
        except Exception as exc:
            logger.warning("Wind auto discovery failed (matches): %s", exc)
            return
        candidates: dict[str, dict[str, Any]] = {}
        for match in matches:
            match_cd = str(match.get("matchCd") or "")
            if not match_cd:
                continue
            try:
                races = await self.sailfish.sync_races(match_cd)
            except Exception as exc:
                logger.warning("Wind auto discovery failed (match %s): %s", match_cd, exc)
                continue
            for race in races:
                race_cd = str(race.get("raceCd") or "")
                if not race_cd or race_cd.startswith(HAWKCAST_PREFIX):
                    continue
                if str(race.get("status") or "") not in WATCH_STATUSES:
                    continue
                candidates[race_cd] = race
        if candidates:
            self._candidates = candidates
            for race_cd in list(self._states):
                if race_cd not in candidates:
                    del self._states[race_cd]
        self.stats.discoveries += 1
        logger.info("Wind auto discovery: %d candidate races", len(self._candidates))

    async def _poll_race(self, race_cd: str) -> None:
        try:
            now_ms = int(time() * 1000)
            snapshot = await self.sailfish.get_snapshot(race_cd, now_ms)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Wind auto snapshot failed for %s: %s", race_cd, exc)
            return
        instruments = [
            item for item in (snapshot.get("windInstrumentList") or [])
            if item.get("windInstrumentCd")
        ]
        state = self._states.setdefault(race_cd, _RaceState())
        raw = pick_main_instrument(instruments)
        if raw is None:
            if state.active:
                state.active = False
                logger.info("Wind auto: buoy gone for %s, stopped", race_cd)
            return
        wind = normalize_wind(raw)
        captured = wind.get("captured_at_ms")
        degree = wind.get("direction_degree")
        speed = wind.get("speed_knots")
        if captured is None or degree is None or speed is None:
            return
        age_ms = max(0, now_ms - captured)
        if age_ms > self.settings.wind_auto_fresh_seconds * 1000:
            if state.active and age_ms > self.settings.wind_auto_stale_seconds * 1000:
                state.active = False
                logger.info("Wind auto: buoy stale for %s (age %ds), stopped", race_cd, age_ms // 1000)
            return
        if not state.active:
            state.active = True
            logger.info(
                "Wind auto: buoy live for %s (%s), started",
                race_cd, wind.get("wind_instrument_name"),
            )
        if captured == state.last_captured_at_ms:
            return
        boat_class = normalize_boat_class(
            snapshot.get("levelName"), snapshot.get("raceName"),
        )
        event = format_event(
            snapshot.get("matchName"), snapshot.get("raceName"), snapshot.get("rounds")
        )
        now = time()
        speed = smoothed_speed(state, speed, now, self.settings.wind_auto_speed_smooth_seconds)
        changed = (
            state.last_degree is None
            or abs(degree - state.last_degree) >= 1.0
            or state.last_speed is None
            or abs(speed - state.last_speed) >= 0.1
        )
        due = now - state.last_post_at >= self.settings.wind_auto_post_interval_seconds
        if not (changed or due):
            return
        ok = await self._post(race_cd, event, degree, speed, boat_class)
        if ok:
            state.last_captured_at_ms = captured
            state.last_post_at = now
            state.last_degree = degree
            state.last_speed = speed

    async def _post(
        self, race_cd: str, event: str, degree: float, speed: float, boat_class: str
    ) -> bool:
        url = (self.settings.wind_auto_exec_url or "").strip()
        if not url or not self._http:
            if not self._warned_no_url:
                self._warned_no_url = True
                logger.warning("Wind auto: WIND_AUTO_EXEC_URL not set, readings skipped")
            return False
        # Token travels in the POST JSON body only - never in the URL, and
        # never logged (see plan note on shared access logs).
        payload = {
            "token": self.settings.wind_auto_ingest_token,
            "event": event,
            "degree_text": format_degree_th(degree),
            "degree_num": degree,
            "speed_kts": speed,
            "boat_class": boat_class,
        }
        async with self._post_semaphore:
            for attempt in range(3):
                try:
                    response = await self._http.post(url, json=payload)
                    data = response.json()
                    break
                except Exception as exc:
                    if attempt == 2:
                        logger.warning("Wind auto POST failed for %s: %s", race_cd, exc)
                        self.stats.errors += 1
                        self.stats.last_error = str(exc) or type(exc).__name__
                        return False
                    await asyncio.sleep(1.0 * (attempt + 1))
        # Apps Script ContentService always returns HTTP 200 - the JSON
        # body field "ok" is the only real success signal. Never trust
        # the status code here (same trap as the old Form endpoint).
        if isinstance(data, dict) and data.get("ok") is True:
            self.stats.posts_ok += 1
            self.stats.last_post_ok_at = time()
            logger.info(
                "Wind auto posted %s [%s] %s %.1fkt (sheet row %s)",
                race_cd, boat_class, payload["degree_text"], speed, data.get("sheetRow"),
            )
            return True
        reason = data.get("reason") if isinstance(data, dict) else data
        logger.warning("Wind auto rejected for %s: %s", race_cd, reason)
        self.stats.posts_rejected += 1
        return False
