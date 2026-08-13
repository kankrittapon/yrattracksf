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


async def require_firebase_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    state = _get_firebase_state(request)
    token = authorization[7:]
    try:
        decoded = await asyncio.to_thread(firebase_auth_sdk.verify_id_token, token, app=state.app)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Firebase ID token") from exc
    role = decoded.get("role") or "viewer"
    return Principal(
        user_id=str(decoded["uid"]),
        email=decoded.get("email"),
        role=str(role),
        claims=decoded,
    )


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
