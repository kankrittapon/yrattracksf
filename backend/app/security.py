import ipaddress
from collections.abc import Callable
from functools import lru_cache
from time import monotonic

import jwt
import httpx
from fastapi import Depends, Header, HTTPException, Request, status
from jwt import PyJWKClient

from .config import Settings, get_settings
from .schemas import Principal

TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(f"{url.rstrip('/')}/auth/v1/.well-known/jwks.json", cache_keys=True)


def _decode_token(token: str, settings: Settings) -> dict:
    options = {"require": ["exp", "sub"], "verify_aud": False}
    try:
        if settings.supabase_jwt_secret:
            return jwt.decode(token, settings.supabase_jwt_secret, algorithms=["HS256"], options=options)
        signing_key = _jwks_client(settings.supabase_url).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            options=options,
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token") from exc


async def require_principal(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    claims = _decode_token(authorization[7:], settings)
    app_metadata = claims.get("app_metadata") or {}
    # user_metadata is user-editable in Supabase and must never grant privileges.
    role = app_metadata.get("role") or "viewer"
    return Principal(
        user_id=str(claims["sub"]),
        email=claims.get("email"),
        role=str(role),
        claims=claims,
    )


async def require_admin(
    principal: Principal = Depends(require_principal),
    settings: Settings = Depends(get_settings),
) -> Principal:
    is_admin = principal.role == "admin"
    if settings.supabase_url and settings.supabase_service_role_key:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{settings.supabase_url.rstrip('/')}/rest/v1/profiles",
                params={"id": f"eq.{principal.user_id}", "select": "role", "limit": "1"},
                headers={
                    "apikey": settings.supabase_service_role_key,
                    "Authorization": f"Bearer {settings.supabase_service_role_key}",
                },
            )
            if response.is_success:
                rows = response.json()
                is_admin = bool(rows and rows[0].get("role") == "admin")
    if not is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    principal.role = "admin"
    return principal


def _peer_address(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def require_tailnet_source(request: Request) -> None:
    """Restrict collector start/stop actions to requests arriving over the Tailscale network.

    Sync/discover/history-import stay reachable from the public internet (see
    planned scope), but arming or overriding a live collector remains
    Tailscale-only since auto-arm-on-sync already covers normal operation
    server-side. Checked via the connecting address falling in Tailscale's
    CGNAT range (100.64.0.0/10) - this needs live verification once Tailscale
    Funnel is enabled, since the exact header/address seen here depends on how
    Tailscale proxies the connection to the local process.
    """
    address = _peer_address(request)
    try:
        in_tailnet = address is not None and ipaddress.ip_address(address) in TAILSCALE_CGNAT
    except ValueError:
        in_tailnet = False
    if not in_tailnet:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action requires the Tailscale-connected admin console",
        )


class SimpleRateLimiter:
    """In-memory sliding-window limiter, keyed by `key_func(request)`.

    Production traffic all arrives through Tailscale Funnel -> this
    process's loopback listener. Verified live (2026-08-13) via a temporary
    /health/_debug_proxy_headers probe: uvicorn runs with --proxy-headers,
    whose default forwarded_allow_ips is "127.0.0.1" - since Funnel's local
    tailscaled always connects over loopback, uvicorn trusts and rewrites
    request.client.host from X-Forwarded-For for every external request.
    That address is NOT the origin browser's IP and is NOT reliably
    per-user: Funnel does not preserve/forward the original public client
    IP to the tailnet hop, so distinct external users can and did collapse
    onto the same address (this was the actual root cause of the 429
    regression - every production user shared one global bucket). IP is
    therefore only trustworthy as a coarse anonymous-abuse signal, never as
    a per-user identity. Authenticated endpoints must key by the verified
    Firebase UID (Principal.user_id, obtained from an already-verified
    Depends chain - never a client-supplied header) instead.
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
    uid = getattr(request.state, "rate_limit_uid", None)
    return f"uid:{uid}" if uid else f"ip:{_peer_address(request) or 'unknown'}"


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

# Stricter and unauthenticated: protects the archive Postgres pool
# (max_size=4) from being exhausted by anonymous public traffic. IP-keyed
# only because there is no verified identity available here - per the
# caveat above, this is a coarse abuse guard, not a per-user guarantee.
public_rate_limit = SimpleRateLimiter(limit=20, window_seconds=60, key_func=lambda r: _peer_address(r) or "unknown")
