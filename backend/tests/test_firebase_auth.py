from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.firebase_auth as firebase_auth
from app.firebase_auth import require_firebase_user, require_race_access
from app.firebase_init import FirebaseState


def _request_with_firebase(available: bool = True) -> SimpleNamespace:
    state = FirebaseState()
    state.available = available
    state.app = object() if available else None
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(firebase=state)))


async def test_require_firebase_user_rejects_missing_bearer_header() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await require_firebase_user(_request_with_firebase(), authorization=None)
    assert exc_info.value.status_code == 401


async def test_require_firebase_user_rejects_when_firebase_unavailable() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await require_firebase_user(_request_with_firebase(available=False), authorization="Bearer sometoken")
    assert exc_info.value.status_code == 503


async def test_require_firebase_user_accepts_valid_token(monkeypatch) -> None:
    """PHASE 19.6: a valid Firebase ID token verifies and produces a Principal
    with role/claims from the decoded token."""
    def fake_verify(token, app=None):
        assert token == "good-token"
        return {"uid": "user-1", "email": "coach@example.com", "role": "coach"}

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)

    principal = await require_firebase_user(_request_with_firebase(), authorization="Bearer good-token")

    assert principal.user_id == "user-1"
    assert principal.role == "coach"
    assert principal.email == "coach@example.com"


async def test_require_firebase_user_rejects_invalid_token(monkeypatch) -> None:
    def fake_verify(token, app=None):
        raise ValueError("bad signature")

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)

    with pytest.raises(HTTPException) as exc_info:
        await require_firebase_user(_request_with_firebase(), authorization="Bearer bad-token")
    assert exc_info.value.status_code == 401


async def test_require_race_access_allows_admin_without_permission_lookup(monkeypatch) -> None:
    def fake_verify(token, app=None):
        return {"uid": "admin-1", "role": "admin"}

    def fail_if_called(*args, **kwargs):
        raise AssertionError("admin should not need a race-permission lookup")

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)
    monkeypatch.setattr(firebase_auth, "_check_race_permission_sync", fail_if_called)

    request = _request_with_firebase()
    principal = await require_firebase_user(request, authorization="Bearer admin-token")
    result = await require_race_access("race-1", request, principal)

    assert result.role == "admin"


async def test_require_race_access_denies_coach_without_grant(monkeypatch) -> None:
    """PHASE 19.7: unauthorized history/race access must be denied."""
    def fake_verify(token, app=None):
        return {"uid": "coach-1", "role": "coach"}

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)
    monkeypatch.setattr(firebase_auth, "_check_race_permission_sync", lambda app, uid, race_cd: False)

    request = _request_with_firebase()
    principal = await require_firebase_user(request, authorization="Bearer coach-token")

    with pytest.raises(HTTPException) as exc_info:
        await require_race_access("race-1", request, principal)
    assert exc_info.value.status_code == 403


async def test_require_race_access_allows_coach_with_grant(monkeypatch) -> None:
    """PHASE 19.8: authorized coach access to a specific race is allowed."""
    def fake_verify(token, app=None):
        return {"uid": "coach-1", "role": "coach"}

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)
    monkeypatch.setattr(
        firebase_auth, "_check_race_permission_sync",
        lambda app, uid, race_cd: uid == "coach-1" and race_cd == "race-1",
    )

    request = _request_with_firebase()
    principal = await require_firebase_user(request, authorization="Bearer coach-token")
    result = await require_race_access("race-1", request, principal)

    assert result.user_id == "coach-1"


async def test_require_race_access_denies_coach_for_a_different_race(monkeypatch) -> None:
    def fake_verify(token, app=None):
        return {"uid": "coach-1", "role": "coach"}

    monkeypatch.setattr(firebase_auth.firebase_auth_sdk, "verify_id_token", fake_verify)
    monkeypatch.setattr(
        firebase_auth, "_check_race_permission_sync",
        lambda app, uid, race_cd: uid == "coach-1" and race_cd == "race-1",
    )

    request = _request_with_firebase()
    principal = await require_firebase_user(request, authorization="Bearer coach-token")

    with pytest.raises(HTTPException) as exc_info:
        await require_race_access("race-2", request, principal)
    assert exc_info.value.status_code == 403
