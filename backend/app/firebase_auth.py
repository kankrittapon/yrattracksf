"""Firebase ID token verification + race-scoped authorization (PHASE 4, 14).

Two dependencies:
  require_firebase_user   - valid Firebase ID token required, any role.
  require_race_access     - additionally requires the caller be an admin
                             (custom claim `role=admin`) or have an
                             explicit grant at racePermissions/{uid}/{raceId}
                             in RTDB (PHASE 4's preferred model: coarse role
                             via custom claims, per-race grants via RTDB
                             nodes rather than a large claims list).

firebase_admin.auth/db calls are synchronous - run via asyncio.to_thread so
a slow/unavailable Firebase call can't block the event loop.
"""

from __future__ import annotations

import asyncio

from fastapi import Depends, Header, HTTPException, Request, status
from firebase_admin import auth as firebase_auth_sdk
from firebase_admin import db as firebase_db

from .firebase_init import FirebaseState
from .schemas import Principal


def _get_firebase_state(request: Request) -> FirebaseState:
    state: FirebaseState | None = getattr(request.app.state, "firebase", None)
    if state is None or not state.available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Firebase authentication is not available",
        )
    return state


def _get_role_sync(app, uid: str) -> str:
    ref = firebase_db.reference(f"/users/{uid}/role", app=app)
    return str(ref.get() or "viewer")


def _verify_id_token_sync(app, token: str) -> dict:
    return firebase_auth_sdk.verify_id_token(token, app=app)


def _verify_session_cookie_sync(app, cookie: str) -> dict:
    return firebase_auth_sdk.verify_session_cookie(cookie, check_revoked=True, app=app)


async def _decode_bearer_token(state: FirebaseState, token: str) -> dict:
    """A caller may present either a short-lived Firebase ID token (used by
    every direct API call, e.g. history/track requests with a token fetched
    via getIdToken()) or a long-lived Firebase session cookie (used by the
    frontend's own first-party session, PHASE 3 - see app/main.py's
    /api/auth/session and frontend/src/app/api/session/route.ts). Both are
    JWT-shaped Bearer tokens from this endpoint's point of view; try ID
    token verification first (the far more common case) and fall back to
    session-cookie verification rather than requiring the caller to specify
    which kind it's sending."""
    try:
        return await asyncio.to_thread(_verify_id_token_sync, state.app, token)
    except Exception:
        pass
    try:
        return await asyncio.to_thread(_verify_session_cookie_sync, state.app, token)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Firebase token/session") from exc


async def require_firebase_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    state = _get_firebase_state(request)
    token = authorization[7:]
    decoded = await _decode_bearer_token(state, token)
    uid = str(decoded["uid"])
    # Role source of truth is RTDB /users/{uid}/role (matches the tested
    # security-rules model: rules read root.child('users').child(auth.uid)
    # .child('role'), not a custom claim) - a custom `role` claim on the
    # token, if present, is honored as a fast path to skip the RTDB round
    # trip, but RTDB is authoritative when no claim is set.
    role = decoded.get("role")
    if not role:
        try:
            role = await asyncio.to_thread(_get_role_sync, state.app, uid)
        except Exception:
            role = "viewer"
    return Principal(
        user_id=uid,
        email=decoded.get("email"),
        role=str(role),
        claims=decoded,
    )


async def require_firebase_admin(principal: Principal = Depends(require_firebase_user)) -> Principal:
    if principal.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return principal


def _check_race_permission_sync(app, uid: str, race_cd: str) -> bool:
    ref = firebase_db.reference(f"/racePermissions/{uid}/{race_cd}", app=app)
    return bool(ref.get())


async def require_race_access(race_cd: str, request: Request, principal: Principal = Depends(require_firebase_user)) -> Principal:
    """Admins pass unconditionally; everyone else needs an explicit grant at
    racePermissions/{uid}/{race_cd} == true in RTDB. race_cd is never
    trusted from the client without this check (PHASE 14)."""
    if principal.role == "admin":
        return principal
    state = _get_firebase_state(request)
    try:
        granted = await asyncio.to_thread(_check_race_permission_sync, state.app, principal.user_id, race_cd)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify race access",
        ) from exc
    if not granted:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this race")
    return principal


def _set_role_sync(app, uid: str, role: str) -> None:
    firebase_db.reference(f"/users/{uid}/role", app=app).set(role)


def _grant_race_permission_sync(app, uid: str, race_cd: str) -> None:
    firebase_db.reference(f"/racePermissions/{uid}/{race_cd}", app=app).set(True)


def _revoke_race_permission_sync(app, uid: str, race_cd: str) -> None:
    firebase_db.reference(f"/racePermissions/{uid}/{race_cd}", app=app).delete()


def _list_race_permissions_sync(app, uid: str) -> dict[str, bool]:
    ref = firebase_db.reference(f"/racePermissions/{uid}", app=app)
    return dict(ref.get() or {})


# -- PHASE 3: session cookie creation/revocation for /api/auth/session --

SESSION_COOKIE_MAX_AGE_SECONDS = 5 * 24 * 60 * 60  # 5 days, Admin SDK's own max is 14 days


def _create_session_cookie_sync(app, id_token: str) -> str:
    import datetime as _dt
    return firebase_auth_sdk.create_session_cookie(
        id_token, expires_in=_dt.timedelta(seconds=SESSION_COOKIE_MAX_AGE_SECONDS), app=app,
    )


def _revoke_refresh_tokens_sync(app, uid: str) -> None:
    firebase_auth_sdk.revoke_refresh_tokens(uid, app=app)


async def create_session_cookie(state: FirebaseState, id_token: str) -> str:
    """Verifies the ID token (fresh sign-in only - Admin SDK requires this
    to be recently issued) and mints a long-lived session cookie value.
    The cookie itself is set by the FRONTEND as a first-party cookie on its
    own domain (frontend/src/app/api/session/route.ts) - the backend never
    sets cookies directly, since the frontend (Vercel) and backend
    (Cloudflare Tunnel) are on different domains and a backend-set cookie
    would be a fragile cross-site cookie subject to browser third-party-
    cookie blocking. Raises HTTPException on an invalid/stale token."""
    try:
        await asyncio.to_thread(_verify_id_token_sync, state.app, id_token)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired Firebase ID token") from exc
    try:
        return await asyncio.to_thread(_create_session_cookie_sync, state.app, id_token)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Could not create session") from exc


async def revoke_session(state: FirebaseState, uid: str) -> None:
    """Logout: revokes all refresh tokens for this user, which invalidates
    every session cookie issued to them (verify_session_cookie's
    check_revoked=True checks this) - not just the one the caller is
    currently holding, since we don't track individual session IDs."""
    await asyncio.to_thread(_revoke_refresh_tokens_sync, state.app, uid)
