import asyncio
import logging
from .hawkcast import router as hawkcast_router
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .archive import ArchiveManager
from .auto_arm import AutoArmMonitor
from .collector import CollectorManager
from .config import get_settings
from .firebase_auth import (
    create_session_cookie,
    require_firebase_admin,
    require_firebase_user,
    require_race_access,
    revoke_session,
)
from .firebase_init import init_firebase, shutdown_firebase
from .firebase_live import FirebaseLivePublisher
from .history import HistoryImportManager
from .local_metadata import LocalRepository
from .public import (
    CACHE_MISS,
    PublicVisibilitySync,
    archive_history_cache,
    catalog_cache,
    get_public_catalog,
    get_public_race,
    race_cache,
)
from .repository import Repository
from .sailfish import SailfishClient
from .telemetry_pipeline import TelemetryPipeline
from .hawkcast_lifecycle import HawkcastLifecycleMonitor
from .tracker import TrackerMonitor
from .wind_auto import WindAutoPublisher
from .schemas import (
    ArmRequest,
    CollectorStatus,
    HistoryBatchRequest,
    MatchVisibilityRequest,
    MatchVisibilityScopeRequest,
    OverrideRequest,
    CreateSessionRequest,
    Principal,
    RaceClassVisibilityRequest,
    RaceSyncRequest,
    SetUserRoleRequest,
)
from .security import (
    authenticated_read_rate_limit,
    auth_session_rate_limit,
    control_rate_limit,
    discover_rate_limit,
    make_uid_rate_limit_dependency,
    public_catalog_rate_limit,
    public_history_rate_limit,
    public_metadata_rate_limit,
    public_wind_current_rate_limit,
)

# Rate-limit key stash dependencies: each wraps the SAME auth callable the
# route already depends on directly, so FastAPI's per-request dependency
# caching means the Firebase token is verified once, not twice - see
# make_uid_rate_limit_dependency's docstring in security.py.
admin_uid_stash = make_uid_rate_limit_dependency(require_firebase_admin)
user_uid_stash = make_uid_rate_limit_dependency(require_firebase_user)
race_access_uid_stash = make_uid_rate_limit_dependency(require_race_access)

settings = get_settings()
logging.basicConfig(level=settings.log_level)
logger = logging.getLogger(__name__)


def _timestamp_iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric > 10_000_000_000:
        numeric /= 1000
    return datetime.fromtimestamp(numeric, UTC).isoformat()


async def _persist_matches(repository: LocalRepository, matches: list[dict[str, Any]]) -> None:
    rows = []
    now = datetime.now(UTC).isoformat()
    for match in matches:
        match_cd = str(match.get("matchCd") or "")
        if not match_cd:
            continue
        rows.append({
            "match_cd": match_cd,
            "name": match.get("matchName") or match_cd,
            "starts_at": _timestamp_iso(match.get("matchStart")),
            "ends_at": _timestamp_iso(match.get("matchEnd")),
            "country": match.get("country"),
            "city": match.get("city"),
            "synced_at": now,
            "raw_metadata": {"source": "admin_discover"},
        })
    await repository.upsert("matches", rows, "match_cd")


async def _persist_races(repository: LocalRepository, races: list[dict[str, Any]]) -> None:
    if not races:
        return
    first = races[0]
    match_cd = str(first.get("matchCd") or "")
    if not match_cd:
        return
    existing = await repository.select(
        "matches", columns="match_cd", filters={"match_cd": f"eq.{match_cd}"}, limit=1
    )
    if existing:
        await repository.update(
            "matches", {"synced_at": datetime.now(UTC).isoformat()}, {"match_cd": match_cd}
        )
    else:
        await _persist_matches(repository, [{
            "matchCd": match_cd,
            "matchName": first.get("matchName") or match_cd,
            "matchStart": first.get("matchStart"),
            "matchEnd": first.get("matchEnd"),
        }])
    classes: dict[str, dict[str, Any]] = {}
    normalized_races: list[dict[str, Any]] = []
    for race in races:
        race_cd = str(race.get("raceCd") or "")
        if not race_cd:
            continue
        level_cd = str(race.get("levelCd") or "")
        if level_cd:
            classes[level_cd] = {
                "level_cd": level_cd,
                "match_cd": match_cd,
                "name": race.get("raceName") or level_cd,
                "logo_url": race.get("levelClassifyLogo"),
                "raw_metadata": {"source": "admin_sync"},
            }
        normalized_races.append({
            "race_cd": race_cd,
            "match_cd": match_cd,
            "level_cd": level_cd or None,
            "name": race.get("raceName"),
            "rounds": race.get("rounds"),
            "group_name": race.get("groupName"),
            "sailfish_status": str(race.get("status") or ""),
            "start_at": _timestamp_iso(race.get("startTime")),
            "end_at": _timestamp_iso(race.get("endTime")),
            "raw_metadata": {"source": "admin_sync"},
            "updated_at": datetime.now(UTC).isoformat(),
        })
    await repository.upsert("race_classes", list(classes.values()), "level_cd")
    await repository.upsert("races", normalized_races, "race_cd")


async def _arm_race(race_cd: str, actor_id: str, reason: str) -> CollectorStatus:
    collector = app.state.collectors.get_or_create(race_cd)
    await app.state.local_repository.update(
        "races",
        {"collection_enabled": True, "tracked_at": datetime.now(UTC).isoformat()},
        {"race_cd": race_cd},
    )
    await app.state.local_repository.audit(actor_id, "collector.arm", race_cd, reason)
    return await collector.arm()


async def _fetch_active_races(local_repository: LocalRepository) -> list[dict[str, Any]]:
    return await local_repository.select(
        "races",
        columns="race_cd",
        filters={"sailfish_status": "eq.50", "collection_enabled": "eq.true"},
    )


async def _bootstrap_active_collectors(app: FastAPI) -> bool:
    """Fetches races that should already be collecting and arms them.

    PHASE 6/10: this used to read from Supabase, which meant a temporary
    Supabase outage delayed auto-resume and (worse) meant Supabase recovery
    could silently auto-arm a stale race row nobody had reviewed. It now
    reads from Local PostgreSQL, which the container's own healthcheck
    already requires to be up - bootstrap is deterministic and local, not
    a network round trip to a third-party cloud service. Returns True on
    success; retried briefly in the background only to absorb a local
    Postgres pool that hasn't finished connecting yet at the very start of
    the process, not to wait out a cloud outage.
    """
    try:
        active_races = await _fetch_active_races(app.state.local_repository)
    except Exception as exc:
        logger.warning("Startup bootstrap: could not fetch active races from local metadata (%s)", exc)
        app.state.health.record_local_metadata_error(exc)
        return False
    app.state.health.record_local_metadata_success()
    for race in active_races:
        await app.state.collectors.get_or_create(str(race["race_cd"])).arm()
    return True


async def _bootstrap_retry_loop(app: FastAPI) -> None:
    delay = settings.local_bootstrap_retry_min_seconds
    while not app.state.health.bootstrap_complete:
        try:
            await asyncio.wait_for(app.state.bootstrap_stop.wait(), timeout=delay)
            return
        except TimeoutError:
            pass
        if await _bootstrap_active_collectors(app):
            app.state.health.bootstrap_complete = True
            logger.info("Startup bootstrap: active-race sync recovered from local metadata")
            return
        delay = min(delay * 2, settings.local_bootstrap_retry_max_seconds)


class HealthState:
    """PHASE 1/10 degraded-mode health tracking - independent of any single
    component so /health/status can report a coherent picture even when
    Local PostgreSQL, Firebase, or (legacy/optional) Supabase are down."""

    def __init__(self) -> None:
        self.bootstrap_complete = False
        self.local_metadata_last_error: str | None = None
        self.local_metadata_last_error_at: datetime | None = None
        self.local_metadata_last_success_at: datetime | None = None

    def record_local_metadata_error(self, exc: Exception) -> None:
        # str(exc) is empty for some exceptions (e.g. a bare TimeoutError),
        # which would otherwise leave /health/status showing "" with no clue
        # what happened - always include the exception type as a fallback.
        self.local_metadata_last_error = str(exc) or f"{type(exc).__name__}"
        self.local_metadata_last_error_at = datetime.now(UTC)

    def record_local_metadata_success(self) -> None:
        self.local_metadata_last_success_at = datetime.now(UTC)

    @property
    def local_metadata_available(self) -> bool:
        if self.local_metadata_last_success_at is None:
            return self.local_metadata_last_error_at is None
        if self.local_metadata_last_error_at is None:
            return True
        return self.local_metadata_last_success_at >= self.local_metadata_last_error_at


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Legacy/optional Supabase client - kept ONLY for: (a) ArchiveManager's
    # cold-storage migration of pre-refactor Supabase telemetry, gated off
    # by default (SUPABASE_LEGACY_ARCHIVE_ENABLED=false), and (b) the
    # collector's optional raw_messages mirror (SUPABASE_RAW_MESSAGES_ENABLED,
    # also off by default). Nothing on the critical runtime path uses it.
    legacy_repository = Repository(settings)
    local_repository = LocalRepository(settings)
    sailfish = SailfishClient(settings)
    app.state.repository = legacy_repository
    app.state.local_repository = local_repository
    app.state.sailfish = sailfish
    app.state.health = HealthState()
    app.state.bootstrap_stop = asyncio.Event()

    # PHASE 3/4: local metadata (races/teams/matches/devices/collector
    # control state/history-import jobs) - starts unconditionally, same as
    # the telemetry pipeline below, since this is now the critical-path
    # store, not Supabase.
    await local_repository.start()

    # Local-PostgreSQL-first telemetry pipeline (queue -> local batch writer
    # -> live-state publisher). Starts unconditionally: local persistence
    # must keep working even if Firebase/Supabase never come up this session.
    app.state.pipeline = TelemetryPipeline(settings)
    await app.state.pipeline.start()

    # PHASE 2/7/10: Firebase RTDB is now the primary live-state publisher.
    # init_firebase() never raises - missing/invalid credentials just leave
    # firebase_state.available False, and FirebaseLivePublisher degrades the
    # same way the old Supabase LiveStateAggregator did (coalesce, backoff,
    # never replay stale state). app.live_sync.LiveStateAggregator (Supabase)
    # is intentionally NOT bound here anymore - it remains importable for
    # historical/back-compat reference only.
    app.state.firebase = init_firebase(settings)
    app.state.live_publisher = FirebaseLivePublisher(settings, app.state.firebase)
    app.state.pipeline.bind_live_publisher(app.state.live_publisher)
    await app.state.live_publisher.start()

    # PHASE 7/8: local metadata repository, not Supabase.
    app.state.history = HistoryImportManager(settings, sailfish, local_repository)
    await app.state.history.start()
    app.state.tracker_monitor = TrackerMonitor(settings, sailfish, local_repository)
    await app.state.tracker_monitor.start()
    app.state.hawkcast_lifecycle_monitor = HawkcastLifecycleMonitor(settings, local_repository)
    await app.state.hawkcast_lifecycle_monitor.start()
    # PHASE 9: legacy/optional cold-archive worker - disabled by default,
    # see supabase_legacy_archive_enabled. Still takes the Supabase
    # repository, since its entire job is migrating data OUT of Supabase.
    app.state.archive = ArchiveManager(settings, legacy_repository)
    await app.state.archive.start()

    # Keeps Firebase RTDB's /publicRaces/{raceId} flags in sync with Local
    # PostgreSQL visibility state, so the public-live RTDB security rule
    # can gate anonymous reads without a blanket ".read": true (see
    # app/public.py docstring and firebase/database.rules.json).
    app.state.public_visibility_sync = PublicVisibilitySync(local_repository, app.state.firebase)
    await app.state.public_visibility_sync.start()

    async def _on_race_finished(race_cd: str, race: dict[str, Any]) -> None:
        await app.state.history.schedule_after_finish(race_cd, race)

    app.state.collectors = CollectorManager(
        settings, sailfish, local_repository, app.state.pipeline,
        on_finished=_on_race_finished, legacy_repository=legacy_repository,
    )

    # Wind-auto publisher (wind-frontend system): independent from the
    # collector/arm pipeline above. No-op unless WIND_AUTO_ENABLED=true.
    app.state.wind_auto = WindAutoPublisher(settings, sailfish)
    await app.state.wind_auto.start()

    # Auto-arm monitor (old-system refactor): arms live-status races on its
    # own, staggered and capped. No-op unless AUTO_ARM_ENABLED=true, and
    # dry-runs (logs only) while AUTO_ARM_DRY_RUN=true.
    app.state.auto_arm = AutoArmMonitor(
        settings, sailfish, app.state.collectors, local_repository
    )
    await app.state.auto_arm.start()

    # PHASE 6/10: local metadata unavailability during startup must not be
    # fatal either (mirrors the same principle Supabase degraded mode was
    # built on) - if Local PostgreSQL's pool hasn't finished connecting yet,
    # retry briefly in the background rather than blocking startup.
    bootstrapped = await _bootstrap_active_collectors(app)
    app.state.health.bootstrap_complete = bootstrapped
    app.state.bootstrap_retry_task = None
    if not bootstrapped:
        app.state.bootstrap_retry_task = asyncio.create_task(
            _bootstrap_retry_loop(app), name="bootstrap-retry"
        )

    yield
    app.state.bootstrap_stop.set()
    if app.state.bootstrap_retry_task:
        app.state.bootstrap_retry_task.cancel()
        await asyncio.gather(app.state.bootstrap_retry_task, return_exceptions=True)
    await app.state.collectors.shutdown()
    await app.state.auto_arm.shutdown()
    await app.state.wind_auto.shutdown()
    await app.state.public_visibility_sync.shutdown()
    await app.state.archive.shutdown()
    await app.state.tracker_monitor.shutdown()
    await app.state.hawkcast_lifecycle_monitor.shutdown()
    await app.state.history.shutdown()
    await app.state.live_publisher.shutdown()
    await app.state.pipeline.shutdown()
    shutdown_firebase(app.state.firebase)
    await sailfish.close()
    await legacy_repository.close()
    await local_repository.close()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.include_router(hawkcast_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "sailfish-collector"}


@app.get("/health/status")
async def health_status() -> dict[str, Any]:
    """PHASE 1/10/11: enough information to answer, without reading logs,
    whether Local PostgreSQL and Firebase are up, whether live sync is
    keeping pace, and whether anything is being dropped. Supabase is
    LEGACY/OPTIONAL (PHASE 20/21) - reported as a static config-derived
    value, never actively probed here, so a down/removed Supabase project
    produces no health-check traffic and no retry spam of its own."""
    health_state: HealthState = app.state.health
    pipeline: TelemetryPipeline = app.state.pipeline
    local_metadata_available = health_state.local_metadata_available
    return {
        "backend": "running",
        "local_metadata": "available" if local_metadata_available else "unavailable",
        "local_metadata_degraded": not local_metadata_available,
        "local_metadata_last_success_at": health_state.local_metadata_last_success_at.isoformat()
        if health_state.local_metadata_last_success_at else None,
        "local_metadata_last_error": health_state.local_metadata_last_error,
        "local_metadata_last_error_at": health_state.local_metadata_last_error_at.isoformat()
        if health_state.local_metadata_last_error_at else None,
        "supabase": "legacy_enabled" if settings.supabase_legacy_archive_enabled else "legacy_disabled",
        "bootstrap_complete": health_state.bootstrap_complete,
        "local_postgres": "available" if pipeline.local_db.available else "unavailable",
        "firebase_available": app.state.firebase.available,
        "firebase_init_error": app.state.firebase.init_error,
        "telemetry": pipeline.status(),
    }


# -- PHASE 3: Firebase session cookie issuance/revocation. The cookie value
# itself is returned in the JSON body, not set as a Set-Cookie header here -
# the frontend (a different domain than this backend, which is reached via
# a Cloudflare Tunnel) sets it as its OWN first-party cookie
# (frontend/src/app/api/session/route.ts), avoiding cross-site
# cookie/SameSite complications entirely. --

@app.post("/api/auth/session", dependencies=[Depends(auth_session_rate_limit)])
async def create_session(body: CreateSessionRequest) -> dict[str, Any]:
    state = app.state.firebase
    if not state.available:
        raise HTTPException(status_code=503, detail="Firebase authentication is not available")
    cookie = await create_session_cookie(state, body.id_token)
    return {"sessionCookie": cookie, "maxAgeSeconds": 5 * 24 * 60 * 60}


@app.delete("/api/auth/session", dependencies=[Depends(user_uid_stash), Depends(authenticated_read_rate_limit)])
async def delete_session(principal: Principal = Depends(require_firebase_user)) -> dict[str, Any]:
    try:
        await revoke_session(app.state.firebase, principal.user_id)
    except Exception:
        # Logout must always succeed from the client's perspective - the
        # frontend clears its own cookie regardless (see api/session/
        # route.ts DELETE), so a transient Admin SDK error here (or a user
        # deleted mid-session) must not surface as a failed logout.
        logger.warning("revoke_session failed for uid=%s during logout (non-fatal)", principal.user_id)
    return {"ok": True}


@app.get("/api/auth/me", dependencies=[Depends(user_uid_stash), Depends(authenticated_read_rate_limit)])
async def get_me(principal: Principal = Depends(require_firebase_user)) -> dict[str, Any]:
    return {"uid": principal.user_id, "email": principal.email, "role": principal.role}


@app.get("/races/discover", dependencies=[Depends(admin_uid_stash), Depends(discover_rate_limit)])
async def discover_races(principal: Principal = Depends(require_firebase_admin)):
    matches = await app.state.sailfish.discover_races()
    await _persist_matches(app.state.local_repository, matches)
    await app.state.local_repository.audit(
        principal.user_id, "matches.discover", None, f"count={len(matches)}"
    )
    return {"items": matches, "total": len(matches)}


@app.post("/races/sync", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def sync_races(body: RaceSyncRequest, principal: Principal = Depends(require_firebase_admin)):
    races = await app.state.sailfish.sync_races(body.match_cd)
    source_by_cd = {str(race.get("raceCd")): race for race in races if race.get("raceCd")}
    race_codes = list(source_by_cd)
    details = await asyncio.gather(*(
        app.state.sailfish.get_admin_race(race_cd) for race_cd in race_codes
    ))
    merged = [
        {**source_by_cd[race_cd], **detail, "raceCd": detail.get("raceCd") or race_cd}
        for race_cd, detail in zip(race_codes, details, strict=True)
    ]
    active = [race for race in merged if str(race.get("status") or "") == "50"]
    waiting = [race for race in merged if str(race.get("status") or "") == "10"]
    finished = [race for race in merged if str(race.get("status") or "") == "99"]
    await _persist_races(app.state.local_repository, merged)
    # NOTE: sync persists race metadata only - it no longer arms collectors.
    # Arming is owned solely by AutoArmMonitor (live status 50 only), so
    # there is exactly one arming path to reason about and no arm-by-proxy
    # that bypasses the control tier.
    await app.state.local_repository.audit(principal.user_id, "races.sync", None, body.match_cd)
    return {
        "items": merged,
        "active": active,
        "waiting": waiting,
        "finished": finished,
        "armed": [],
        "collectors": [],
        "history_imports": [],
    }


ARCHIVE_ATHLETE_QUERY = (
    "select id, race_cd, team_cd, team_name, sail_no, device_cd, nationality, "
    "captured_at_ms, received_at_ms, sog_knots, cog_degree, latitude, longitude, "
    "relative_signed_degree, relative_angle_degree, upwind_vmg_knots, vmc_knots, "
    "wind_reading_captured_at_ms, phase, created_at "
    "from athlete_readings where race_cd = $1 and team_cd = $2 "
    "order by captured_at_ms limit 10000"
)

PUBLIC_ARCHIVE_ATHLETE_QUERY = (
    "select a.team_cd, a.team_name, a.sail_no, a.nationality, a.captured_at_ms, "
    "a.sog_knots, a.cog_degree, w.speed_knots as wind_speed_knots, "
    "w.direction_degree as wind_direction_degree, a.relative_signed_degree, "
    "a.relative_angle_degree, a.upwind_vmg_knots, a.vmc_knots "
    "from athlete_readings a "
    "left join wind_readings w "
    "  on w.race_cd = a.race_cd and w.captured_at_ms = a.wind_reading_captured_at_ms "
    "where a.race_cd = $1 and a.team_cd = $2 "
    "  and ($3::bigint is null or a.captured_at_ms >= $3) "
    "  and ($4::bigint is null or a.captured_at_ms <= $4) "
    "  and ($5::int <= 1 or mod((a.captured_at_ms / 1000)::bigint, least(greatest($5::int, 1), 60)) = 0) "
    "order by a.captured_at_ms limit 10000"
)


async def _public_archived_race(race_cd: str) -> dict[str, Any] | None:
    """Mirrors get_public_athlete_history's visibility check for archived races."""
    races = await app.state.local_repository.select(
        "races",
        columns="race_cd,match_cd,level_cd,sailfish_status,archived_at",
        filters={"race_cd": f"eq.{race_cd}"},
        limit=1,
    )
    if not races:
        return None
    race = races[0]
    if str(race.get("sailfish_status") or "") != "99" or not race.get("archived_at"):
        return None
    matches = await app.state.local_repository.select(
        "matches", columns="is_public", filters={"match_cd": f"eq.{race['match_cd']}"}, limit=1
    )
    if not matches or not matches[0].get("is_public"):
        return None
    classes = await app.state.local_repository.select(
        "race_classes",
        columns="public_history_enabled",
        filters={"level_cd": f"eq.{race['level_cd']}"},
        limit=1,
    )
    if not classes or not classes[0].get("public_history_enabled"):
        return None
    return race


@app.get("/archive/athlete-history", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def archive_athlete_history(
    race_cd: str, team_cd: str, principal: Principal = Depends(require_firebase_admin)
):
    # Reads the always-on local telemetry pool (app.state.pipeline.local_db),
    # not app.state.archive.pool - ArchiveManager's own pool only exists
    # when SUPABASE_LEGACY_ARCHIVE_ENABLED=true, but cold-archived data lives
    # in this same local Postgres instance regardless of which path put it
    # there (legacy Supabase migration or the new local-first history import).
    pool = app.state.pipeline.local_db.pool
    if not pool:
        raise HTTPException(status_code=503, detail="Local telemetry database unavailable")
    async with pool.acquire() as connection:
        rows = await connection.fetch(ARCHIVE_ATHLETE_QUERY, race_cd, team_cd)
    return [dict(row) for row in rows]


@app.get("/public/catalog", dependencies=[Depends(public_catalog_rate_limit)])
async def public_catalog() -> dict[str, Any]:
    """Local-PostgreSQL-backed replacement for the legacy Supabase RPC
    get_public_race_catalog - see app/public.py for the ported visibility
    semantics. Cached briefly (catalog_cache) - the real defense against
    concurrent anonymous traffic (which the ingress tunnel may collapse
    onto one address, see security.py's _global_key) is this cache turning
    many browser-side requests into ~1 Postgres query per TTL window, not
    the rate limiter, which is sized as a coarse circuit breaker on top."""
    cached = catalog_cache.get("catalog")
    if cached is not CACHE_MISS:
        return cached
    items = await get_public_catalog(app.state.local_repository)
    response = {"items": items, "total": len(items)}
    catalog_cache.set("catalog", response)
    return response


@app.get("/public/race", dependencies=[Depends(public_metadata_rate_limit)])
async def public_race(race_cd: str) -> dict[str, Any]:
    """Local-PostgreSQL-backed replacement for the legacy Supabase RPC
    get_public_race's metadata fields - live telemetry is intentionally
    not embedded here, see app/public.py module docstring. Cached briefly
    per race_cd (race_cache) for the same reason as public_catalog above -
    this endpoint is polled every 5s per open browser tab."""
    cached = race_cache.get(race_cd)
    if cached is not CACHE_MISS:
        if cached is None:
            raise HTTPException(status_code=404, detail="Race not available")
        return cached
    result = await get_public_race(app.state.local_repository, race_cd)
    race_cache.set(race_cd, result)
    if result is None:
        raise HTTPException(status_code=404, detail="Race not available")
    return result


@app.get("/public/archive/athlete-history", dependencies=[Depends(public_history_rate_limit)])
async def public_archive_athlete_history(
    race_cd: str,
    team_cd: str,
    from_ms: int | None = None,
    to_ms: int | None = None,
    sample_seconds: int = Query(default=1, ge=1, le=60),
):
    """Bounded (query itself caps at 10000 rows, sample_seconds clamped to
    1-60 both here and again defensively in SQL) and cached: archived data
    is immutable once a race is finished, so a much longer TTL
    (archive_history_cache, 5 minutes) is safe and meaningfully cuts
    Postgres load for a popular finished race's replay/CSV export."""
    cache_key = (race_cd, team_cd, from_ms, to_ms, sample_seconds)
    cached = archive_history_cache.get(cache_key)
    if cached is not CACHE_MISS:
        if cached is None:
            raise HTTPException(status_code=404, detail="Race not available")
        return cached
    if not await _public_archived_race(race_cd):
        archive_history_cache.set(cache_key, None)
        raise HTTPException(status_code=404, detail="Race not available")
    pool = app.state.pipeline.local_db.pool
    if not pool:
        raise HTTPException(status_code=503, detail="Local telemetry database unavailable")
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            PUBLIC_ARCHIVE_ATHLETE_QUERY, race_cd, team_cd, from_ms, to_ms, sample_seconds
        )
    result = [dict(row) for row in rows]
    archive_history_cache.set(cache_key, result)
    return result


@app.get("/public/wind/current", dependencies=[Depends(public_wind_current_rate_limit)])
async def public_wind_current() -> dict[str, Any]:
    """Latest live wind reading per match, straight from wind_auto's
    in-memory state - not the Google Sheet (which lags: smoothed, posted
    only on a meaningful change or every wind_auto_post_interval_seconds).
    Meant to be polled by the Apps Script wind dashboard server-side
    (UrlFetchApp), not a browser, so no CORS setup is needed here.
    No-op / empty list if WIND_AUTO_ENABLED=false or nothing is live."""
    wind_auto: WindAutoPublisher | None = getattr(app.state, "wind_auto", None)
    if wind_auto is None:
        return {"matches": []}
    return {"matches": wind_auto.current_readings()}


MAX_TRACK_POINTS = 5000
VALID_RESOLUTIONS = {"raw", "1s", "2s", "5s", "10s"}


def _validate_resolution(resolution: str) -> str:
    if resolution not in VALID_RESOLUTIONS:
        raise HTTPException(status_code=400, detail=f"resolution must be one of {sorted(VALID_RESOLUTIONS)}")
    return resolution


@app.get("/api/races/{race_cd}/track", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def race_track(
    race_cd: str,
    from_ms: int | None = None,
    to_ms: int | None = None,
    resolution: str = "raw",
    max_points: int = 2000,
    team_cd: str | None = None,
    principal: Principal = Depends(require_race_access),
) -> dict[str, Any]:
    """PHASE 9/14: reads local Postgres, never Supabase - this is the
    history/replay path, decoupled from live-state publishing so a large
    query here can never add latency to the live pipeline. Auth is Firebase
    ID token + race-scoped RTDB grant (require_race_access) - Firebase
    verification is the single authority, there is no second network gate."""
    _validate_resolution(resolution)
    points = await app.state.pipeline.local_db.fetch_track(
        race_cd,
        team_cd=team_cd,
        from_ms=from_ms,
        to_ms=to_ms,
        resolution=resolution,
        max_points=min(max_points, MAX_TRACK_POINTS),
    )
    return {"race_cd": race_cd, "resolution": resolution, "count": len(points), "points": points}


@app.get("/api/races/{race_cd}/athletes/{team_cd}/track", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def athlete_track(
    race_cd: str,
    team_cd: str,
    from_ms: int | None = None,
    to_ms: int | None = None,
    resolution: str = "raw",
    max_points: int = 5000,
    principal: Principal = Depends(require_race_access),
) -> dict[str, Any]:
    _validate_resolution(resolution)
    points = await app.state.pipeline.local_db.fetch_track(
        race_cd,
        team_cd=team_cd,
        from_ms=from_ms,
        to_ms=to_ms,
        resolution=resolution,
        max_points=min(max_points, MAX_TRACK_POINTS),
    )
    return {"race_cd": race_cd, "team_cd": team_cd, "resolution": resolution, "count": len(points), "points": points}


@app.get("/api/races/{race_cd}/replay", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def race_replay(
    race_cd: str,
    from_ms: int | None = None,
    to_ms: int | None = None,
    resolution: str = "5s",
    max_points: int = 2000,
    principal: Principal = Depends(require_race_access),
) -> dict[str, Any]:
    """Multi-team replay: same downsampled read, defaults to a coarser
    resolution than /track since replay renders every boat at once."""
    _validate_resolution(resolution)
    points = await app.state.pipeline.local_db.fetch_track(
        race_cd, from_ms=from_ms, to_ms=to_ms, resolution=resolution,
        max_points=min(max_points, MAX_TRACK_POINTS),
    )
    return {"race_cd": race_cd, "resolution": resolution, "count": len(points), "points": points}


@app.get("/api/races/{race_cd}/wind-track", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def race_wind_track(
    race_cd: str,
    wind_instrument_cd: str | None = None,
    from_ms: int | None = None,
    to_ms: int | None = None,
    resolution: str = "raw",
    max_points: int = 2000,
    principal: Principal = Depends(require_race_access),
) -> dict[str, Any]:
    """PHASE 6 (closeout session): closes the last CRITICAL Supabase
    dependency - the live page's wind-trend chart used to query Supabase
    `wind_readings` directly. Reads Local PostgreSQL, same auth model as
    /track (Firebase ID token + race-scoped RTDB grant)."""
    _validate_resolution(resolution)
    points = await app.state.pipeline.local_db.fetch_wind_track(
        race_cd,
        wind_instrument_cd=wind_instrument_cd,
        from_ms=from_ms,
        to_ms=to_ms,
        resolution=resolution,
        max_points=min(max_points, MAX_TRACK_POINTS),
    )
    return {"race_cd": race_cd, "resolution": resolution, "count": len(points), "points": points}


# -- PHASE 15: race/team/match listing, backed by local metadata, not Supabase --

def _is_admin(principal: Principal) -> bool:
    return principal.role == "admin"


async def _authorized_race_cds(principal: Principal) -> set[str] | None:
    """None means "no restriction" (admin). A set means "only these races"
    (coach) - looked up from the same RTDB racePermissions node
    require_race_access checks per-race, but fetched once here for a list
    endpoint instead of N per-race round trips."""
    if _is_admin(principal):
        return None
    from .firebase_auth import _list_race_permissions_sync
    state = app.state.firebase
    granted = await asyncio.to_thread(_list_race_permissions_sync, state.app, principal.user_id)
    return {race_cd for race_cd, allowed in granted.items() if allowed}


@app.get("/api/matches", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def list_matches(principal: Principal = Depends(require_firebase_admin)) -> dict[str, Any]:
    """Match listing is currently admin-only (coaches browse by authorized
    race, not by match) - see /api/races for the coach-scoped listing."""
    matches = await app.state.local_repository.select("matches", order="updated_at.desc", limit=200)
    return {"items": matches, "total": len(matches)}


@app.get("/api/races", dependencies=[Depends(user_uid_stash), Depends(authenticated_read_rate_limit)])
async def list_races(
    status: str | None = None,
    match_cd: str | None = None,
    source: str | None = None,
    principal: Principal = Depends(require_firebase_user),
) -> dict[str, Any]:
    """PHASE 15/16: replaces the frontend's direct `supabase.from("races")`
    query. Coaches see only races they're authorized for (via RTDB
    racePermissions); admins see everything."""
    filters: dict[str, str] = {}
    if status:
        filters["sailfish_status"] = f"eq.{status}"
    if match_cd:
        filters["match_cd"] = f"eq.{match_cd}"
    races = await app.state.local_repository.select(
        "races", filters=filters or None, order="updated_at.desc", limit=200,
    )
    if source:
        races = [r for r in races if str(r.get("raw_metadata", {}).get("source", "")) == source]
    authorized = await _authorized_race_cds(principal)
    if authorized is not None:
        races = [r for r in races if str(r["race_cd"]) in authorized]
    await _attach_match_and_class(races)
    return {"items": races, "total": len(races)}


async def _attach_match_and_class(races: list[dict[str, Any]]) -> None:
    """LocalRepository has no join support - races/matches/race_classes are
    separate small tables, so this fetches the referenced rows once per
    unique match_cd/level_cd and nests them, matching the shape the
    frontend previously got for free from a Supabase PostgREST embed
    (`match:matches(name)`, `race_class:race_classes(name)`)."""
    match_cds = {r["match_cd"] for r in races if r.get("match_cd")}
    level_cds = {r["level_cd"] for r in races if r.get("level_cd")}
    matches_by_cd: dict[str, dict[str, Any]] = {}
    classes_by_cd: dict[str, dict[str, Any]] = {}
    if match_cds:
        rows = await app.state.local_repository.select(
            "matches", columns="match_cd,name", filters={"match_cd": f"in.({','.join(match_cds)})"},
        )
        matches_by_cd = {r["match_cd"]: {"name": r["name"]} for r in rows}
    if level_cds:
        rows = await app.state.local_repository.select(
            "race_classes",
            columns="level_cd,name,public_live_enabled,public_history_enabled",
            filters={"level_cd": f"in.({','.join(level_cds)})"},
        )
        classes_by_cd = {
            r["level_cd"]: {
                "name": r["name"],
                "public_live_enabled": r["public_live_enabled"],
                "public_history_enabled": r["public_history_enabled"],
            }
            for r in rows
        }
    for race in races:
        race["match"] = matches_by_cd.get(race.get("match_cd"))
        race["race_class"] = classes_by_cd.get(race.get("level_cd"))


@app.get("/api/races/{race_cd}", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def get_race(race_cd: str, principal: Principal = Depends(require_race_access)) -> dict[str, Any]:
    rows = await app.state.local_repository.select("races", filters={"race_cd": f"eq.{race_cd}"}, limit=1)
    if not rows:
        raise HTTPException(status_code=404, detail="Race not found")
    return rows[0]


@app.get("/api/races/{race_cd}/teams", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def list_race_teams(race_cd: str, principal: Principal = Depends(require_race_access)) -> dict[str, Any]:
    teams = await app.state.local_repository.select("teams", filters={"race_cd": f"eq.{race_cd}"}, limit=500)
    return {"race_cd": race_cd, "items": teams, "total": len(teams)}


@app.get("/api/races/{race_cd}/devices", dependencies=[Depends(race_access_uid_stash), Depends(authenticated_read_rate_limit)])
async def list_race_devices(race_cd: str, principal: Principal = Depends(require_race_access)) -> dict[str, Any]:
    devices = await app.state.local_repository.select("devices", filters={"race_cd": f"eq.{race_cd}"}, limit=500)
    return {"race_cd": race_cd, "items": devices, "total": len(devices)}


# -- PHASE 23: Firebase permissions administration (admin-only, Admin SDK only -
# clients never get direct RTDB write access, see firebase/database.rules.json) --

@app.get("/api/admin/users/{uid}/race-permissions", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def get_user_race_permissions(uid: str, principal: Principal = Depends(require_firebase_admin)) -> dict[str, Any]:
    from .firebase_auth import _list_race_permissions_sync
    state = app.state.firebase
    granted = await asyncio.to_thread(_list_race_permissions_sync, state.app, uid)
    return {"uid": uid, "race_cds": sorted(race_cd for race_cd, allowed in granted.items() if allowed)}


@app.post("/api/admin/users/{uid}/race-permissions/{race_cd}", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def grant_user_race_permission(
    uid: str, race_cd: str, principal: Principal = Depends(require_firebase_admin),
) -> dict[str, Any]:
    from .firebase_auth import _grant_race_permission_sync
    state = app.state.firebase
    await asyncio.to_thread(_grant_race_permission_sync, state.app, uid, race_cd)
    await app.state.local_repository.audit(principal.user_id, "permissions.grant", race_cd, f"uid={uid}")
    return {"uid": uid, "race_cd": race_cd, "granted": True}


@app.delete("/api/admin/users/{uid}/race-permissions/{race_cd}", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def revoke_user_race_permission(
    uid: str, race_cd: str, principal: Principal = Depends(require_firebase_admin),
) -> dict[str, Any]:
    from .firebase_auth import _revoke_race_permission_sync
    state = app.state.firebase
    await asyncio.to_thread(_revoke_race_permission_sync, state.app, uid, race_cd)
    await app.state.local_repository.audit(principal.user_id, "permissions.revoke", race_cd, f"uid={uid}")
    return {"uid": uid, "race_cd": race_cd, "granted": False}


@app.post("/api/admin/users/{uid}/role", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def set_user_role(
    uid: str, body: SetUserRoleRequest, principal: Principal = Depends(require_firebase_admin),
) -> dict[str, Any]:
    from .firebase_auth import _set_role_sync
    state = app.state.firebase
    await asyncio.to_thread(_set_role_sync, state.app, uid, body.role)
    await app.state.local_repository.audit(principal.user_id, "permissions.set_role", None, f"uid={uid}:role={body.role}")
    return {"uid": uid, "role": body.role}


@app.get("/history-imports", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def list_history_imports(principal: Principal = Depends(require_firebase_admin)):
    return {
        "items": await app.state.local_repository.select(
            "history_imports", order="scheduled_for.desc", limit=100
        )
    }


@app.get("/history-imports/{race_cd}", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def get_history_import(race_cd: str, principal: Principal = Depends(require_firebase_admin)):
    rows = await app.state.local_repository.select(
        "history_imports", filters={"race_cd": f"eq.{race_cd}"}, limit=1
    )
    if not rows:
        raise HTTPException(status_code=404, detail="History import not scheduled")
    return rows[0]


@app.post("/history-imports/{race_cd}/retry", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def retry_history_import(race_cd: str, principal: Principal = Depends(require_firebase_admin)):
    races = await app.state.local_repository.select(
        "races", columns="race_cd,sailfish_status", filters={"race_cd": f"eq.{race_cd}"}, limit=1
    )
    if not races:
        raise HTTPException(status_code=404, detail="Race not found")
    if str(races[0].get("sailfish_status") or "") != "99":
        raise HTTPException(status_code=409, detail="Race is not finished")
    await app.state.history.retry_now(race_cd)
    await app.state.local_repository.audit(principal.user_id, "history.retry", race_cd, None)
    return {"race_cd": race_cd, "status": "pending"}


@app.post("/history-imports/batch", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def batch_history_import(
    body: HistoryBatchRequest,
    principal: Principal = Depends(require_firebase_admin),
):
    unique_codes = list(dict.fromkeys(body.race_cds))
    races = await app.state.local_repository.select(
        "races",
        columns="race_cd,sailfish_status",
        filters={"race_cd": f"in.({','.join(unique_codes)})"},
        limit=100,
    )
    by_code = {str(item["race_cd"]): item for item in races}
    accepted: list[str] = []
    skipped: list[dict[str, str]] = []
    for race_cd in unique_codes:
        race = by_code.get(race_cd)
        if not race:
            skipped.append({"race_cd": race_cd, "reason": "ไม่พบรอบการแข่งขัน"})
        elif str(race.get("sailfish_status") or "") != "99":
            skipped.append({"race_cd": race_cd, "reason": "การแข่งขันยังไม่จบ"})
        else:
            await app.state.history.retry_now(race_cd)
            accepted.append(race_cd)
    await app.state.local_repository.audit(
        principal.user_id,
        "history.batch",
        None,
        f"accepted={len(accepted)},skipped={len(skipped)}",
    )
    return {"accepted": accepted, "skipped": skipped}


@app.post("/matches/{match_cd}/visibility", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def set_match_visibility(
    match_cd: str,
    body: MatchVisibilityRequest,
    principal: Principal = Depends(require_firebase_admin),
):
    rows = await app.state.local_repository.select(
        "matches", columns="match_cd", filters={"match_cd": f"eq.{match_cd}"}, limit=1
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Match not found")
    await app.state.local_repository.update("matches", {"is_public": body.is_public}, {"match_cd": match_cd})
    await app.state.local_repository.audit(
        principal.user_id,
        "match.visibility",
        None,
        f"{match_cd}:public={body.is_public}",
    )
    return {"match_cd": match_cd, "is_public": body.is_public}


@app.post("/matches/{match_cd}/public-scope", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def set_match_public_scope(
    match_cd: str,
    body: MatchVisibilityScopeRequest,
    principal: Principal = Depends(require_firebase_admin),
):
    matches = await app.state.local_repository.select(
        "matches", columns="match_cd", filters={"match_cd": f"eq.{match_cd}"}, limit=1
    )
    if not matches:
        raise HTTPException(status_code=404, detail="Match not found")
    filters = {"match_cd": match_cd}
    if body.level_cd:
        classes = await app.state.local_repository.select(
            "race_classes",
            columns="level_cd",
            filters={"match_cd": f"eq.{match_cd}", "level_cd": f"eq.{body.level_cd}"},
            limit=1,
        )
        if not classes:
            raise HTTPException(status_code=404, detail="Race class not found in this match")
        filters["level_cd"] = body.level_cd
    await app.state.local_repository.update(
        "race_classes",
        {
            "public_live_enabled": body.is_public,
            "public_history_enabled": body.is_public,
        },
        filters,
    )
    if body.is_public or body.level_cd is None:
        await app.state.local_repository.update(
            "matches", {"is_public": body.is_public}, {"match_cd": match_cd}
        )
    elif body.level_cd:
        remaining = await app.state.local_repository.select(
            "race_classes",
            columns="level_cd",
            filters={
                "match_cd": f"eq.{match_cd}",
                "public_live_enabled": "eq.true",
            },
            limit=1,
        )
        if not remaining:
            await app.state.local_repository.update(
                "matches", {"is_public": False}, {"match_cd": match_cd}
            )
    scope = body.level_cd or "all"
    await app.state.local_repository.audit(
        principal.user_id,
        "match.public_scope",
        None,
        f"{match_cd}:scope={scope}:public={body.is_public}",
    )
    return {
        "match_cd": match_cd,
        "level_cd": body.level_cd,
        "is_public": body.is_public,
    }


@app.post("/race-classes/{level_cd}/visibility", dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)])
async def set_race_class_visibility(
    level_cd: str,
    body: RaceClassVisibilityRequest,
    principal: Principal = Depends(require_firebase_admin),
):
    rows = await app.state.local_repository.select(
        "race_classes", columns="level_cd", filters={"level_cd": f"eq.{level_cd}"}, limit=1
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Race class not found")
    await app.state.local_repository.update(
        "race_classes",
        body.model_dump(),
        {"level_cd": level_cd},
    )
    await app.state.local_repository.audit(
        principal.user_id,
        "race_class.visibility",
        None,
        f"{level_cd}:live={body.public_live_enabled},history={body.public_history_enabled}",
    )
    return {"level_cd": level_cd, **body.model_dump()}


@app.get(
    "/collectors",
    response_model=list[CollectorStatus],
    dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)],
)
async def list_collectors(principal: Principal = Depends(require_firebase_admin)):
    return [collector.status for collector in app.state.collectors.collectors.values()]


@app.get(
    "/collectors/{race_cd}",
    response_model=CollectorStatus,
    dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)],
)
async def get_collector(race_cd: str, principal: Principal = Depends(require_firebase_admin)):
    collector = app.state.collectors.collectors.get(race_cd)
    if not collector:
        raise HTTPException(status_code=404, detail="Collector not found")
    return collector.status


@app.post(
    "/collectors/{race_cd}/arm",
    response_model=CollectorStatus,
    dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)],
)
async def arm_collector(race_cd: str, body: ArmRequest, principal: Principal = Depends(require_firebase_admin)):
    return await _arm_race(race_cd, principal.user_id, body.reason)


@app.post(
    "/collectors/{race_cd}/start-override",
    response_model=CollectorStatus,
    dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)],
)
async def start_override(race_cd: str, body: OverrideRequest, principal: Principal = Depends(require_firebase_admin)):
    collector = app.state.collectors.collectors.get(race_cd)
    if not collector or collector.status.state in {"idle", "completed", "error"}:
        raise HTTPException(status_code=409, detail="Arm the collector before manual start")
    await app.state.local_repository.audit(principal.user_id, "collector.start_override", race_cd, body.reason)
    return await collector.start_override()


@app.post(
    "/collectors/{race_cd}/stop",
    response_model=CollectorStatus,
    dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)],
)
async def stop_collector(race_cd: str, body: OverrideRequest, principal: Principal = Depends(require_firebase_admin)):
    collector = app.state.collectors.collectors.get(race_cd)
    if not collector:
        raise HTTPException(status_code=404, detail="Collector not found")
    await app.state.local_repository.update(
        "races", {"collection_enabled": False}, {"race_cd": race_cd}
    )
    await app.state.local_repository.audit(principal.user_id, "collector.stop", race_cd, body.reason)
    return await collector.stop()


@app.post(
    "/collectors/{race_cd}/retry",
    response_model=CollectorStatus,
    dependencies=[Depends(admin_uid_stash), Depends(control_rate_limit)],
)
async def retry_collector(race_cd: str, body: ArmRequest, principal: Principal = Depends(require_firebase_admin)):
    collector = app.state.collectors.get_or_create(race_cd)
    await collector.stop()
    await app.state.local_repository.update(
        "races",
        {"collection_enabled": True, "tracked_at": datetime.now(UTC).isoformat()},
        {"race_cd": race_cd},
    )
    await app.state.local_repository.audit(principal.user_id, "collector.retry", race_cd, body.reason)
    return await collector.arm()


@app.get("/diagnostics/{race_cd}", dependencies=[Depends(admin_uid_stash), Depends(authenticated_read_rate_limit)])
async def diagnostics(race_cd: str, principal: Principal = Depends(require_firebase_admin)):
    collector = app.state.collectors.collectors.get(race_cd)
    return {
        "race_cd": race_cd,
        "collector": collector.status.model_dump(mode="json") if collector else None,
        "live_token": app.state.collectors.token_provider.diagnostics(),
        "raw_retention_days": settings.raw_retention_days,
        "wind_freshness_seconds": settings.wind_freshness_seconds,
        "live_binary_decoder": "capture-only-until-schema-confirmed",
    }
