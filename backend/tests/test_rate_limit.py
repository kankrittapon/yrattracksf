"""Rate-limit regression coverage (Tailscale Funnel 429 investigation).

Root cause: SimpleRateLimiter used to key solely off request.client.host,
which collapses to one shared bucket for all users behind Tailscale Funnel
(uvicorn's --proxy-headers trusts the loopback-connecting tailscaled and
rewrites client.host from X-Forwarded-For, but Funnel does not preserve the
original browser's IP - verified live via a temporary debug endpoint).
These tests cover the fix: per-verified-Firebase-UID keying for
authenticated endpoints, and confirm two different users never share a
bucket even when their requests otherwise look identical.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.security import (
    SimpleRateLimiter,
    _uid_key,
    make_uid_rate_limit_dependency,
)


def _fake_request(*, client_host: str | None = "1.2.3.4", uid: str | None = None):
    client = SimpleNamespace(host=client_host) if client_host else None
    state = SimpleNamespace(rate_limit_uid=uid)
    return SimpleNamespace(headers={}, client=client, state=state)


async def test_default_ip_key_blocks_after_limit_exhausted() -> None:
    limiter = SimpleRateLimiter(limit=3, window_seconds=60)
    request = _fake_request(client_host="9.9.9.9")
    for _ in range(3):
        await limiter(request)
    with pytest.raises(HTTPException) as exc_info:
        await limiter(request)
    assert exc_info.value.status_code == 429


async def test_two_uids_behind_same_ip_do_not_share_a_bucket() -> None:
    """The actual regression: Funnel makes every user look like the same
    IP, so the limiter must key by verified UID, not address, once one is
    available - otherwise one user's traffic exhausts everyone's budget."""
    limiter = SimpleRateLimiter(limit=2, window_seconds=60, key_func=_uid_key)
    same_ip = "127.0.0.1"

    user_a = _fake_request(client_host=same_ip, uid="firebase-uid-a")
    for _ in range(2):
        await limiter(user_a)
    with pytest.raises(HTTPException):
        await limiter(user_a)

    # A different verified user, same source address, must still have their
    # own untouched budget.
    user_b = _fake_request(client_host=same_ip, uid="firebase-uid-b")
    await limiter(user_b)
    await limiter(user_b)


async def test_uid_key_falls_back_to_ip_when_unauthenticated() -> None:
    request = _fake_request(client_host="5.6.7.8", uid=None)
    assert _uid_key(request) == "ip:5.6.7.8"


async def test_uid_key_uses_stashed_uid_not_a_raw_header() -> None:
    """The limiter must never trust a client-supplied header as identity -
    only the uid already stashed by a verified auth dependency."""
    request = _fake_request(client_host="5.6.7.8", uid="verified-uid-123")
    assert _uid_key(request) == "uid:verified-uid-123"


async def test_make_uid_rate_limit_dependency_stashes_verified_principal_uid() -> None:
    from app.schemas import Principal

    async def fake_auth_dependency() -> Principal:
        return Principal(user_id="stashed-uid", role="admin")

    stash = make_uid_rate_limit_dependency(fake_auth_dependency)
    request = _fake_request(client_host="1.1.1.1", uid=None)

    await stash(request, principal=await fake_auth_dependency())

    assert request.state.rate_limit_uid == "stashed-uid"


async def test_normal_dashboard_polling_volume_does_not_exhaust_authenticated_read_budget() -> None:
    """Simulates loadWorkspaceData's 4 parallel reads plus several
    useVisibleInterval poll cycles for a single authenticated user - must
    not 429 under ordinary use."""
    limiter = SimpleRateLimiter(limit=120, window_seconds=60, key_func=_uid_key)
    request = _fake_request(client_host="127.0.0.1", uid="dashboard-user")

    # One initial load (4 requests) plus ~20 poll cycles worth of reads.
    for _ in range(4 + 20 * 4):
        await limiter(request)
