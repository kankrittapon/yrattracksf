"""Firebase Admin SDK init (PHASE 2) - safe, never crashes FastAPI startup.

If credentials are missing/invalid, `FirebaseState.available` stays False
and every Firebase-dependent feature (live publish, ID-token verification)
degrades gracefully instead of raising during lifespan - mirrors how
Supabase unavailability is handled (see app/main.py HealthState).
"""

from __future__ import annotations

import logging
from typing import Any

import firebase_admin
from firebase_admin import credentials

from .config import Settings

logger = logging.getLogger(__name__)


class FirebaseState:
    def __init__(self) -> None:
        self.available = False
        self.app: firebase_admin.App | None = None
        self.init_error: str | None = None


def init_firebase(settings: Settings) -> FirebaseState:
    state = FirebaseState()
    if not settings.firebase_project_id and not settings.firebase_credentials_path:
        state.init_error = "FIREBASE_PROJECT_ID/FIREBASE_CREDENTIALS_PATH not configured"
        logger.warning("Firebase Admin not configured - Firebase features disabled (%s)", state.init_error)
        return state
    try:
        options: dict[str, Any] = {}
        if settings.firebase_database_url:
            options["databaseURL"] = settings.firebase_database_url
        if settings.firebase_project_id:
            options["projectId"] = settings.firebase_project_id
        if settings.firebase_credentials_path:
            cred = credentials.Certificate(settings.firebase_credentials_path)
        else:
            # Falls back to GOOGLE_APPLICATION_CREDENTIALS or workload
            # identity - the standard Admin SDK discovery mechanism.
            cred = credentials.ApplicationDefault()
        state.app = firebase_admin.initialize_app(cred, options, name=f"yrat-{id(settings)}")
        state.available = True
    except Exception as exc:
        state.init_error = str(exc) or type(exc).__name__
        logger.warning("Firebase Admin initialization failed - degraded mode (%s)", state.init_error)
    return state


def shutdown_firebase(state: FirebaseState) -> None:
    if state.app is not None:
        try:
            firebase_admin.delete_app(state.app)
        except Exception:
            pass
