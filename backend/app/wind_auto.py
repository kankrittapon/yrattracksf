"""Automatic wind-buoy publisher for the wind-frontend system.

Subscribes to ONE race's `/topic/BUOY_DATA_<raceCd>` WebSocket per MATCH
(the same live feed the SailFish web UI's compass widget uses -
reverse-engineered from the site's own minified JS and network traffic),
and POSTs wind direction/speed to the Google Apps Script doPost() endpoint,
which appends rows to the raw sheet.

One WebSocket per match, not per race: every race within a match shares
the same physical wind buoy on the course, so subscribing separately per
race just produced duplicate rows with identical readings under different
race codes. A single "primary" race per match is picked (preferring a live
one) purely to have a topic name to subscribe to - the reading itself
applies to the whole match. Each posted row carries a `source` field
(which race's feed produced it) for traceability, not for filtering.

This module previously polled the REST `getRaceDatas` snapshot endpoint on
a timer instead. That endpoint turned out to lag the live WebSocket feed
significantly (readings observed stuck for 10+ seconds while the on-screen
compass kept climbing) - REST is still used for discovering candidate
matches/races (that barely changes), but the wind reading itself now comes
from the same live push channel the page displays.

Independent from the legacy collector/arm pipeline: this module never
touches CollectorManager's local DB, Firebase, or Supabase - though it does
share the same cached SailFish live token (LiveTokenProvider) since both
need one to open a WebSocket. Disabled by default (WIND_AUTO_ENABLED=false);
enable only after the Apps Script doPost() side is deployed and
WIND_AUTO_EXEC_URL/WIND_AUTO_INGEST_TOKEN are set.
"""

import asyncio
import base64
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from time import time
from typing import Any

import httpx
import websockets

from .config import Settings
from .decoder import decode_buoy_frame, decode_live_frame
from .live_token import LiveTokenProvider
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

# Race statuses worth watching (10=waiting, 50=live). 99=finished is
# excluded - the freshness gate below would drop it anyway, this is just
# a prefilter to avoid opening WebSockets for dead races every cycle.
WATCH_STATUSES = {"10", "50"}
LIVE_STATUS = "50"

# HawkCast races are namespaced and have no SailFish WebSocket topic - same
# guard as TrackerMonitor.
HAWKCAST_PREFIX = "hawkcast:"


def format_degree_th(degree: float) -> str:
    """Format a wind-from degree like the extension: '{TH} ({deg}°)'.

    The sheet's REGEX extracts the trailing number, so the parenthesized
    degree at the end is load-bearing - keep it.
    """
    name = TH_DIRECTIONS[int(round(degree / 45.0)) % 8]
    return f"{name} ({degree:g}°)"


def format_event(match_name: Any, race_name: Any, rounds: Any) -> str:
    """Build the event label, parity with the extension (commas removed)."""
    parts = [str(part).strip() for part in (match_name, race_name) if part]
    label = " ".join(parts)
    if rounds not in (None, ""):
        label = f"{label} R{rounds}".strip()
    return label.replace(",", " ") or "SailFish Race"


def format_source(race_name: Any, rounds: Any) -> str:
    """Label which race's feed a posted reading actually came from.

    Not for filtering (every race in a match shares one physical buoy) -
    just traceability, in case a reading ever looks off and someone needs
    to know which race's WebSocket topic it was read from.
    """
    parts = [str(part).strip() for part in (race_name,) if part]
    label = " ".join(parts)
    if rounds not in (None, ""):
        label = f"{label} R{rounds}".strip()
    return label or "SailFish"


def smoothed_speed(state: "_MatchState", speed: float, now: float, window_seconds: float) -> float:
    """Rolling average of raw instantaneous speed readings over `window_seconds`.

    Even the live WebSocket feed jumps around a lot sample-to-sample in
    light wind. Averaging our own recent samples keeps posted values from
    swinging wildly between two ~3s-apart readings.
    """
    state.speed_samples.append((now, speed))
    cutoff = now - window_seconds
    while state.speed_samples and state.speed_samples[0][0] < cutoff:
        state.speed_samples.popleft()
    total = sum(value for _, value in state.speed_samples)
    return total / len(state.speed_samples)


def pick_primary_race(races: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick one race per match to subscribe the shared buoy's topic to.

    Prefers a currently-live (status 50) race so the topic is actually
    broadcasting; falls back to the first watchable race otherwise.
    """
    if not races:
        return None
    for race in races:
        if str(race.get("status") or "") == LIVE_STATUS:
            return race
    return races[0]


@dataclass
class _MatchState:
    active: bool = False
    locked_wind_instrument_cd: str | None = None
    last_captured_at_ms: int | None = None
    last_post_at: float = 0.0
    last_degree: float | None = None
    last_speed: float | None = None
    speed_samples: deque[tuple[float, float]] = field(default_factory=deque)
    # Updated on every fresh WS frame regardless of whether it was posted to
    # the sheet (posting is throttled; this isn't - see current_readings()).
    live_degree: float | None = None
    live_speed: float | None = None
    live_updated_at: float = 0.0


@dataclass
class WindAutoStats:
    matches_watched: int = 0
    matches_active: int = 0
    posts_ok: int = 0
    posts_rejected: int = 0
    errors: int = 0
    last_post_ok_at: float | None = None
    last_error: str | None = None
    discoveries: int = 0


class WindAutoPublisher:
    """Subscribe to one live BUOY_DATA WebSocket per match and POST readings to Apps Script."""

    def __init__(self, settings: Settings, sailfish: SailfishClient) -> None:
        self.settings = settings
        self.sailfish = sailfish
        self.token_provider = LiveTokenProvider(settings, sailfish)
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._http: httpx.AsyncClient | None = None
        self._states: dict[str, _MatchState] = {}
        # match_cd -> {"match_name": ..., "primary_race_cd": ..., "race": {...}}
        self._matches: dict[str, dict[str, Any]] = {}
        self._watchers: dict[str, asyncio.Task[None]] = {}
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
        for watcher in self._watchers.values():
            watcher.cancel()
        if self._watchers:
            await asyncio.gather(*self._watchers.values(), return_exceptions=True)
        self._watchers.clear()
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
        self.stats.matches_watched = len(self._matches)
        self._sync_watchers()
        self.stats.matches_active = sum(state.active for state in self._states.values())

    def _sync_watchers(self) -> None:
        """Start a WebSocket watcher for every new match, stop watchers for dropped ones."""
        for match_cd in self._matches:
            existing = self._watchers.get(match_cd)
            if existing is None or existing.done():
                self._watchers[match_cd] = asyncio.create_task(
                    self._watch_match(match_cd), name=f"wind-auto-ws:{match_cd}"
                )
        for match_cd in list(self._watchers):
            if match_cd not in self._matches:
                self._watchers.pop(match_cd).cancel()
                self._states.pop(match_cd, None)

    async def _discover(self) -> None:
        """Refresh the candidate match/race list via the admin open-race lists.

        Independent from the local DB/arm pipeline: uses SailFish's own
        match + open-race endpoints. Failures keep the previous candidate
        set so one bad discovery never stops publishing. Picks one
        "primary" race per match (preferring a live one) to subscribe -
        every race in a match shares the same physical buoy, so watching
        more than one race per match would just duplicate readings.
        """
        try:
            matches = await self.sailfish.discover_races()
        except Exception as exc:
            logger.warning("Wind auto discovery failed (matches): %s", exc)
            return
        discovered: dict[str, dict[str, Any]] = {}
        for match in matches:
            match_cd = str(match.get("matchCd") or "")
            if not match_cd:
                continue
            try:
                races = await self.sailfish.sync_races(match_cd)
            except Exception as exc:
                logger.warning("Wind auto discovery failed (match %s): %s", match_cd, exc)
                continue
            watchable = [
                race for race in races
                if str(race.get("raceCd") or "") and not str(race.get("raceCd")).startswith(HAWKCAST_PREFIX)
                and str(race.get("status") or "") in WATCH_STATUSES
            ]
            primary = pick_primary_race(watchable)
            if primary is None:
                continue
            discovered[match_cd] = {
                "match_name": match.get("matchName"),
                "primary_race_cd": str(primary.get("raceCd")),
                "race": primary,
            }
        if discovered:
            self._matches = discovered
        self.stats.discoveries += 1
        logger.info("Wind auto discovery: %d candidate matches", len(self._matches))

    async def _watch_match(self, match_cd: str) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            match = self._matches.get(match_cd)
            if match is None:
                return
            race_cd = match["primary_race_cd"]
            try:
                await self._consume_match_ws(match_cd, race_cd)
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Wind auto WS error for match %s (race %s): %s", match_cd, race_cd, exc)
                self.stats.errors += 1
                self.stats.last_error = str(exc) or type(exc).__name__
            state = self._states.get(match_cd)
            if state and state.active:
                state.active = False
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(backoff * 2, 30.0)

    async def _consume_match_ws(self, match_cd: str, race_cd: str) -> None:
        token = await self.token_provider.get_valid_token(race_cd)
        url = self.sailfish.websocket_url(token)
        async with websockets.connect(url, ping_interval=None, close_timeout=10) as socket:
            connected = json.loads(await socket.recv())
            if connected.get("v") != "CONNECTED":
                raise RuntimeError("Unexpected SailFish WebSocket greeting")
            await socket.send(
                json.dumps({"subscribe": f"/topic/BUOY_DATA_{race_cd}"}, separators=(",", ":"))
            )
            heartbeat = asyncio.create_task(self._heartbeat(socket))
            try:
                while not self._stop.is_set():
                    receive = asyncio.create_task(socket.recv())
                    stopping = asyncio.create_task(self._stop.wait())
                    done, pending = await asyncio.wait(
                        {receive, stopping}, return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    if stopping in done:
                        return
                    await self._handle_ws_message(match_cd, str(receive.result()))
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    async def _heartbeat(self, socket: Any) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(10)
            await socket.send("\n")

    async def _handle_ws_message(self, match_cd: str, message: str) -> None:
        frame = decode_live_frame(message)
        if frame.kind != "binary":
            return
        try:
            binary = base64.b64decode(frame.payload["base64"])
        except Exception:
            return
        wind = decode_buoy_frame(binary)
        if wind is None:
            return
        await self._process_wind_reading(match_cd, wind)

    async def _process_wind_reading(self, match_cd: str, wind: dict[str, Any]) -> None:
        match = self._matches.get(match_cd)
        if match is None:
            return
        captured = wind.get("captured_at_ms")
        degree = wind.get("direction_degree")
        speed = wind.get("speed_knots")
        if captured is None or degree is None or speed is None:
            return
        state = self._states.setdefault(match_cd, _MatchState())
        wind_instrument_cd = wind.get("wind_instrument_cd")
        if wind_instrument_cd:
            if state.locked_wind_instrument_cd is None:
                state.locked_wind_instrument_cd = wind_instrument_cd
            elif wind_instrument_cd != state.locked_wind_instrument_cd:
                return  # a different instrument on this topic - ignore it
        now_ms = int(time() * 1000)
        age_ms = max(0, now_ms - captured)
        if age_ms > self.settings.wind_auto_fresh_seconds * 1000:
            if state.active and age_ms > self.settings.wind_auto_stale_seconds * 1000:
                state.active = False
                logger.info("Wind auto: buoy stale for match %s (age %ds), stopped", match_cd, age_ms // 1000)
            return
        if not state.active:
            state.active = True
            logger.info("Wind auto: buoy live for match %s, started", match_cd)
        if captured == state.last_captured_at_ms:
            return
        race = match["race"]
        event = format_event(match.get("match_name"), race.get("raceName"), race.get("rounds"))
        source = format_source(race.get("raceName"), race.get("rounds"))
        now = time()
        speed = smoothed_speed(state, speed, now, self.settings.wind_auto_speed_smooth_seconds)
        # Every fresh frame updates the "live now" fields, independent of
        # the post-to-sheet throttle below - current_readings() reads these.
        state.live_degree = degree
        state.live_speed = speed
        state.live_updated_at = now
        changed = (
            state.last_degree is None
            or abs(degree - state.last_degree) >= 1.0
            or state.last_speed is None
            or abs(speed - state.last_speed) >= 0.1
        )
        due = now - state.last_post_at >= self.settings.wind_auto_post_interval_seconds
        if not (changed or due):
            return
        ok = await self._post(match_cd, event, degree, speed, source)
        if ok:
            state.last_captured_at_ms = captured
            state.last_post_at = now
            state.last_degree = degree
            state.last_speed = speed

    def current_readings(self) -> list[dict[str, Any]]:
        """Snapshot of the latest live reading per match, for a realtime endpoint.

        Unlike the posted sheet rows (throttled - only on a meaningful
        change or every wind_auto_post_interval_seconds), this reflects
        the newest WS frame for each match, whatever it was. A match drops
        out once its buoy goes stale (age > wind_auto_stale_seconds).
        """
        now = time()
        readings: list[dict[str, Any]] = []
        for match_cd, state in self._states.items():
            if not state.active or state.live_degree is None or state.live_speed is None:
                continue
            match = self._matches.get(match_cd)
            if match is None:
                continue
            race = match["race"]
            readings.append({
                "match_cd": match_cd,
                "match_name": match.get("match_name"),
                "source": format_source(race.get("raceName"), race.get("rounds")),
                "degree": state.live_degree,
                "degree_text": format_degree_th(state.live_degree),
                "speed_kts": round(state.live_speed, 2),
                "age_seconds": round(max(0.0, now - state.live_updated_at), 1),
            })
        return readings

    async def _post(
        self, match_cd: str, event: str, degree: float, speed: float, source: str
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
            "source": source,
        }
        async with self._post_semaphore:
            for attempt in range(3):
                try:
                    response = await self._http.post(url, json=payload)
                    data = response.json()
                    break
                except Exception as exc:
                    if attempt == 2:
                        logger.warning("Wind auto POST failed for match %s: %s", match_cd, exc)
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
                "Wind auto posted match %s [%s] %s %.1fkt (sheet row %s)",
                match_cd, source, payload["degree_text"], speed, data.get("sheetRow"),
            )
            return True
        reason = data.get("reason") if isinstance(data, dict) else data
        logger.warning("Wind auto rejected for match %s: %s", match_cd, reason)
        self.stats.posts_rejected += 1
        return False
