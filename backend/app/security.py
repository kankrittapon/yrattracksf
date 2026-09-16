from collections.abc import Callable
from time import monotonic

from fastapi import Depends, HTTPException, Request

from .schemas import Principal


class SimpleRateLimiter:
    """In-memory sliding-window limiter, keyed by `key_func(request)`.

    Production traffic originally all arrived through Tailscale Funnel ->
    this process's loopback listener. Verified live (2026-08-13) via a
    temporary /health/_debug_proxy_headers probe: uvicorn runs with
    --proxy-headers, whose default forwarded_allow_ips is "127.0.0.1" -
    since Funnel's local tailscaled always connected over loopback, uvicorn
    trusted and rewrote request.client.host from X-Forwarded-For for every
    external request. That address was NOT the origin browser's IP and was
    NOT reliably per-user: Funnel did not preserve/forward the original
    public client IP to the tailnet hop, so distinct external users could
    and did collapse onto the same address (this was the actual root cause
    of the 429 regression - every production user shared one global
    bucket).

    Ingress has since moved to a Cloudflare Tunnel sidecar (see
    docker-compose.yml's sailfish-cloudflared service) - same loopback
    topology (network_mode: host -> http://localhost:8000), but Cloudflare
    Tunnel's default behavior does forward the real visitor IP (via
    Cf-Connecting-Ip / a proper X-Forwarded-For chain), unlike what was
    empirically found with Funnel above. That hasn't been re-verified live
    with a fresh proxy-headers probe the same way the original Tailscale
    finding was, so this stays keyed globally (_global_key) rather than
    per-IP for now out of caution - re-running the /health probe against
    the Cloudflare path would be worth doing before trusting IP as a
    per-user key here.

    Either way: IP is only trustworthy as a coarse anonymous-abuse signal,
    never as a per-user identity, until that's verified. Authenticated
    endpoints must key by the verified Firebase UID (Principal.user_id,
    obtained from an already-verified Depends chain - never a
    client-supplied header) instead.
    """

    def __init__(
        self,
        limit: int = 30,
        window_seconds: int = 60,
        key_func: Callable[[Request], str] | None = None,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._key_func = key_func or self._default_key
        self._requests: dict[str, list[float]] = {}

    @staticmethod
    def _default_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    async def __call__(self, request: Request) -> None:
        key = self._key_func(request)
        now = monotonic()
        recent = [item for item in self._requests.get(key, []) if now - item < self.window_seconds]
        if len(recent) >= self.limit:
            raise HTTPException(status_code=429, detail="Too many requests")
        recent.append(now)
        self._requests[key] = recent
        if len(self._requests) > 10000:
            self._requests = {
                host: items
                for host, items in self._requests.items()
                if items and now - items[-1] < self.window_seconds
            }


def _uid_key(request: Request) -> str:
    # Set by require_uid_rate_limit_key below, from an already-verified
    # Principal - never read directly off a client-supplied header.
    # The ip: fallback only triggers if the stash dependency was forgotten
    # on a route; it is a coarse abuse signal, never an identity.
    uid = getattr(request.state, "rate_limit_uid", None)
    if uid:
        return f"uid:{uid}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


def make_uid_rate_limit_dependency(auth_dependency):
    """Build a dependency that stashes the verified Principal's uid on
    request.state so a SimpleRateLimiter(key_func=_uid_key) declared on the
    same route can key by it. Relies on FastAPI caching identical Depends()
    callables per-request, so this does not trigger a second token
    verification when the route also depends on auth_dependency directly.
    """

    async def _stash_uid(request: Request, principal: Principal = Depends(auth_dependency)) -> None:
        request.state.rate_limit_uid = principal.user_id

    return _stash_uid


# Read-heavy dashboard endpoints (races/matches/collectors/history-imports/
# auth-me), keyed per verified Firebase UID: generous enough that normal
# polling (multiple useVisibleInterval loops at 3-10s) never trips it for a
# single user, but still bounds a single account's request rate.
authenticated_read_rate_limit = SimpleRateLimiter(limit=120, window_seconds=60, key_func=_uid_key)

# Mutating/control endpoints (arm/stop/sync/visibility/admin), keyed per
# verified Firebase UID: tighter than reads since these have side effects.
control_rate_limit = SimpleRateLimiter(limit=60, window_seconds=60, key_func=_uid_key)

# /races/discover specifically: each call makes an expensive outbound
# SailFish API request, so it gets its own strict per-UID budget separate
# from ordinary control actions.
discover_rate_limit = SimpleRateLimiter(limit=6, window_seconds=60, key_func=_uid_key)

def _global_key(_: Request) -> str:
    """Every anonymous public request shares this one bucket, on purpose.

    Verified live (2026-08-14, under Tailscale Funnel ingress at the time):
    3 concurrent anonymous browser tabs doing completely ordinary polling
    collapsed 15/36 requests into 429s under the old IP-keyed
    public_rate_limit(20/min) - because, per the same Funnel behavior
    documented on SimpleRateLimiter above, every anonymous visitor's
    connecting address collapsed onto the same value, so an IP-keyed
    limiter was never actually rate-limiting per visitor: it was silently
    rate-limiting the entire public site's aggregate traffic to
    20 requests/minute. Pretending the Funnel relay address is a unique
    visitor identity was the bug, not a low limit - so the fix is not a
    bigger IP-keyed number, it's being honest that this key is global and
    sizing the limit as a coarse circuit-breaker accordingly.

    Ingress is now a Cloudflare Tunnel instead (see SimpleRateLimiter's
    docstring) - Cloudflare typically forwards the real visitor IP where
    Funnel didn't, but that's not yet re-verified live here, so this stays
    global rather than switching back to IP-keyed on an unverified
    assumption. Per-visitor fairness is structurally impossible at this
    layer without a client
    identity signal this codebase has decided not to trust (see PHASE 3
    of the public-rate-limit fix: no unsigned X-Client-ID/X-User-ID header
    is ever treated as a security identity). Real abuse protection comes
    from bounded queries + short-lived response caching (app/public.py),
    not from this number - this limiter exists only as a last-resort
    circuit breaker if caching and query bounds are somehow bypassed.
    """
    return "global"


# Catalog: fetched once per page load, cheap, cached (see app/public.py
# _CATALOG_CACHE) - sized generously above any plausible legitimate
# aggregate load, since cache hits already absorb most repeat traffic.
public_catalog_rate_limit = SimpleRateLimiter(limit=600, window_seconds=60, key_func=_global_key)

# Race metadata: polled every 5s per open tab (~12/min/tab) - measured
# live, 3 concurrent tabs alone produce ~36/min. Cached for a few seconds
# (app/public.py _RACE_CACHE) so concurrent pollers of the same race
# mostly hit cache, not Postgres. Sized for dozens of concurrent viewers.
public_metadata_rate_limit = SimpleRateLimiter(limit=600, window_seconds=60, key_func=_global_key)

# Archive history: navigation-driven (team/race switches), not polled:
# expected frequency is much lower than metadata polling, but each query
# is heavier - see PUBLIC_ARCHIVE_ATHLETE_QUERY's bounds (max 10000 rows,
# clamped sample_seconds) in app/main.py, plus a longer-TTL cache
# (archived data is immutable) in app/public.py.
public_history_rate_limit = SimpleRateLimiter(limit=300, window_seconds=60, key_func=_global_key)

# Session minting (POST /api/auth/session) is an unauthenticated oracle:
# anyone can exchange any Firebase ID token for a backend verdict, so it
# gets a global-bucket circuit breaker like the public endpoints (no UID
# exists yet to key by at this point).
auth_session_rate_limit = SimpleRateLimiter(limit=60, window_seconds=60, key_func=_global_key)

# HawkCast bridge ingest (POST /internal/hawkcast/ingest) authenticates
# with a static bearer token, not a Firebase UID. The bridge is a single
# client sending batched calls, so a generous global bucket only guards
# against a leaked token being used to flood the pipeline - the 1000
# items/call cap in app/hawkcast.py remains the primary bound.
hawkcast_ingest_rate_limit = SimpleRateLimiter(limit=120, window_seconds=60, key_func=_global_key)

# Wind-auto "current reading" snapshot: called server-side by the Apps
# Script wind dashboard (UrlFetchApp, not a browser fetch - no CORS
# involved), polled every few seconds. Cheap (in-memory dict read, no
# SailFish/DB round-trip), sized generously.
public_wind_current_rate_limit = SimpleRateLimiter(limit=300, window_seconds=60, key_func=_global_key)
