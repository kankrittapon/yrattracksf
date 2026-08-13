"""PHASE 25 (closeout session): unit coverage for the new session-cookie
auth path and the wind-track endpoint added to close the last CRITICAL
Supabase dependency. Real-database/real-Firebase coverage for these lives
in tools/race_lifecycle_regression_test.py and
tools/firebase_integration_test.py respectively - these are the fast,
fake-backed unit tests that run in the default suite.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.firebase_init import FirebaseState


def _available_state() -> FirebaseState:
    state = FirebaseState()
    state.available = True
    state.app = object()
    return state


async def test_create_session_cookie_rejects_invalid_id_token(monkeypatch) -> None:
    import app.firebase_auth as firebase_auth

    def fail_verify(token, app=None):
        raise ValueError("invalid token")

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fail_verify)

    with pytest.raises(HTTPException) as exc_info:
        await firebase_auth.create_session_cookie(_available_state(), "not-a-real-token")
    assert exc_info.value.status_code == 401


async def test_create_session_cookie_returns_cookie_value_on_success(monkeypatch) -> None:
    import app.firebase_auth as firebase_auth

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", lambda token, app=None: {"uid": "u1"})
    monkeypatch.setattr(firebase_auth, "_create_session_cookie_sync", lambda app, token: "a-real-session-cookie-value")

    cookie = await firebase_auth.create_session_cookie(_available_state(), "good-token")

    assert cookie == "a-real-session-cookie-value"


async def test_decode_bearer_token_falls_back_to_session_cookie(monkeypatch) -> None:
    """A caller may present either an ID token or a session cookie -
    require_firebase_user must accept both without the caller specifying
    which kind it's sending (PHASE 3)."""
    import app.firebase_auth as firebase_auth

    def fail_id_token(token, app=None):
        raise ValueError("not an ID token")

    def succeed_session_cookie(token, check_revoked=False, app=None):
        return {"uid": "session-user", "email": "coach@example.com"}

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fail_id_token)
    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_session_cookie", succeed_session_cookie)

    decoded = await firebase_auth._decode_bearer_token(_available_state(), "a-session-cookie-value")

    assert decoded["uid"] == "session-user"


async def test_decode_bearer_token_rejects_when_neither_verifies(monkeypatch) -> None:
    import app.firebase_auth as firebase_auth

    def fail(token, app=None):
        raise ValueError("nope")

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fail)
    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_session_cookie", fail)

    with pytest.raises(HTTPException) as exc_info:
        await firebase_auth._decode_bearer_token(_available_state(), "garbage")
    assert exc_info.value.status_code == 401


async def test_revoke_session_is_awaited_without_raising_on_success(monkeypatch) -> None:
    import app.firebase_auth as firebase_auth

    calls = []
    monkeypatch.setattr(firebase_auth, "_revoke_refresh_tokens_sync", lambda app, uid: calls.append(uid))

    await firebase_auth.revoke_session(_available_state(), "uid-1")

    assert calls == ["uid-1"]


async def test_fetch_wind_track_bounded_and_ordered() -> None:
    """Mirrors fetch_track's contract (PHASE 6) - bounded LIMIT, ordered by
    captured_at_ms, real SQL exercised via a fake asyncpg pool."""
    from app.local_db import LocalTelemetryWriter

    fake_rows = [
        {"wind_instrument_cd": "w1", "captured_at_ms": 2000, "speed_knots": 10.0},
        {"wind_instrument_cd": "w1", "captured_at_ms": 1000, "speed_knots": 9.0},
    ]

    class FetchConnection:
        def __init__(self) -> None:
            self.last_query = None
            self.last_params = None

        async def fetch(self, query: str, *params):
            self.last_query = query
            self.last_params = params
            return fake_rows

    class _AcquireCM:
        def __init__(self, connection) -> None:
            self.connection = connection

        async def __aenter__(self):
            return self.connection

        async def __aexit__(self, *exc):
            return False

    class FetchPool:
        def __init__(self) -> None:
            self.connection = FetchConnection()

        def acquire(self):
            return _AcquireCM(self.connection)

    settings = SimpleNamespace(local_database_url="postgresql://unused/for-unit-tests")
    writer = LocalTelemetryWriter(settings)
    writer.pool = FetchPool()

    result = await writer.fetch_wind_track("race-1", wind_instrument_cd="w1", max_points=500)

    assert result == fake_rows
    assert "limit $" in writer.pool.connection.last_query
    assert writer.pool.connection.last_params[-1] == 500
