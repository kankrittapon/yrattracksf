"""Coverage for the public-runtime rate-limit/caching fix (2026-08-14).

Root cause: /public/catalog, /public/race, /public/archive/athlete-history
shared one IP-keyed SimpleRateLimiter(20/min). Verified live that Tailscale
Funnel collapses distinct anonymous browsers onto one connecting address
(see app/security.py's _global_key docstring) - so that limiter was never
actually per-visitor, it was silently capping the WHOLE public site's
aggregate traffic at 20 req/min. 3 concurrent anonymous tabs doing
completely ordinary polling produced 15/36 429s in production.

Fix: honest global-keyed coarse limiters sized well above measured
legitimate traffic, backed by short-TTL response caching (the real
protection - concurrent pollers of the same race mostly hit cache, not
Postgres).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.public import CACHE_MISS, TTLCache
from app.security import (
    SimpleRateLimiter,
    _global_key,
    public_catalog_rate_limit,
    public_history_rate_limit,
    public_metadata_rate_limit,
)


def _fake_request(client_host: str = "1.2.3.4"):
    return SimpleNamespace(headers={}, client=SimpleNamespace(host=client_host), state=SimpleNamespace())


def test_global_key_ignores_client_address() -> None:
    """The whole point of the fix: this key must NOT vary by IP/header -
    that was the bug (Funnel-collapsed IP pretending to be per-visitor)."""
    assert _global_key(_fake_request("1.1.1.1")) == _global_key(_fake_request("9.9.9.9"))


def test_production_limiters_are_global_keyed_not_ip_keyed() -> None:
    """Pins the actual configured production instances, not just a fresh
    copy - the exact bug was that these used to be IP-keyed."""
    for limiter in (public_catalog_rate_limit, public_metadata_rate_limit, public_history_rate_limit):
        assert limiter._key_func is _global_key


async def test_normal_public_browsing_volume_never_429s() -> None:
    """Simulates 3 concurrent anonymous tabs each polling /public/race
    every 5s for 60s (~36 total requests) - the exact scenario that
    produced 15/36 429s in production under the old shared 20/min limiter.
    Must not 429 under a fresh limiter configured with the same limit as
    production's public_metadata_rate_limit (isolated instance so this
    test can't be polluted by / pollute other tests sharing the real
    module-level singleton, which accumulates real time-based state across
    the whole test session)."""
    limiter = SimpleRateLimiter(limit=public_metadata_rate_limit.limit, window_seconds=60, key_func=_global_key)
    request = _fake_request()
    for _ in range(36):
        await limiter(request)


async def test_public_catalog_and_metadata_limiters_are_independent() -> None:
    """Splitting into per-route limiters (PHASE 4) means exhausting one
    must not affect another - catalog is fetched once per page load and
    should never be starved by metadata polling."""
    metadata_limiter = SimpleRateLimiter(limit=10, window_seconds=60, key_func=_global_key)
    catalog_limiter = SimpleRateLimiter(limit=10, window_seconds=60, key_func=_global_key)
    request = _fake_request()

    for _ in range(10):
        await metadata_limiter(request)
    with pytest.raises(HTTPException):
        await metadata_limiter(request)

    # Catalog is a separate instance/bucket entirely - must be unaffected.
    await catalog_limiter(request)


async def test_history_limiter_still_protects_against_abusive_burst() -> None:
    """PHASE 8 abuse test: a genuine burst (far beyond any plausible
    legitimate navigation pattern) must still 429 - the coarse global
    limiter is a real circuit breaker, not disabled. Uses production's
    actual configured limit on an isolated instance."""
    limiter = SimpleRateLimiter(limit=public_history_rate_limit.limit, window_seconds=60, key_func=_global_key)
    request = _fake_request()
    for _ in range(limiter.limit):
        await limiter(request)
    with pytest.raises(HTTPException) as exc_info:
        await limiter(request)
    assert exc_info.value.status_code == 429


async def test_concurrent_anonymous_visitors_share_the_bucket_by_design() -> None:
    """Documents the accepted trade-off (PHASE 9): because Funnel collapses
    visitor identity, protection here is necessarily global/aggregate, not
    per-visitor - this test pins that the limiter treats two different
    source addresses as the same bucket (matching real Funnel behavior),
    which is why the limit must be sized for aggregate legitimate load."""
    limiter = SimpleRateLimiter(limit=10, window_seconds=60, key_func=_global_key)
    visitor_a = _fake_request("10.0.0.1")
    visitor_b = _fake_request("10.0.0.2")
    for _ in range(10):
        await limiter(visitor_a)
    with pytest.raises(HTTPException):
        await limiter(visitor_b)


def test_ttl_cache_hits_within_ttl() -> None:
    cache = TTLCache(ttl_seconds=60)
    cache.set("k", "v")
    assert cache.get("k") == "v"


def test_ttl_cache_expires_after_ttl() -> None:
    cache = TTLCache(ttl_seconds=-1)  # already expired
    cache.set("k", "v")
    assert cache.get("k") is CACHE_MISS


def test_ttl_cache_miss_for_unknown_key() -> None:
    cache = TTLCache(ttl_seconds=60)
    assert cache.get("nope") is CACHE_MISS


def test_ttl_cache_bounded_size_evicts_oldest() -> None:
    cache = TTLCache(ttl_seconds=60, max_size=2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)
    assert len(cache._store) == 2
    assert cache.get("a") is CACHE_MISS  # oldest evicted
    assert cache.get("c") == 3


def test_ttl_cache_can_store_none_as_a_valid_negative_result() -> None:
    """Used for negative-caching 'race not visible/not found' - must be
    distinguishable from an actual cache miss."""
    cache = TTLCache(ttl_seconds=60)
    cache.set("private-race", None)
    assert cache.get("private-race") is None


def test_frontend_public_page_does_not_retry_on_429() -> None:
    """PHASE 2: no immediate-retry-on-429 logic should exist on the public
    page - a failed request should surface a message, not hammer the
    (globally-shared, per PHASE 3) limiter harder."""
    import pathlib

    page = pathlib.Path(__file__).resolve().parent.parent.parent / "frontend/src/app/public/page.tsx"
    text = page.read_text()
    assert "429" not in text, "found explicit 429 handling that might indicate a retry path"


def test_frontend_archive_history_fetch_is_keyed_only_on_relevant_params() -> None:
    """PHASE 2: loadArchiveHistory must only refetch when mode/raceCd/teamCd
    change (useCallback dependency array), not on every render - otherwise
    immutable archived data gets refetched unnecessarily, defeating
    PHASE 5's caching."""
    import pathlib
    import re

    page = pathlib.Path(__file__).resolve().parent.parent.parent / "frontend/src/app/public/page.tsx"
    text = page.read_text()
    match = re.search(r"loadArchiveHistory = useCallback\(.*?\}, \[(.*?)\]\);", text, re.DOTALL)
    assert match, "could not find loadArchiveHistory useCallback in public/page.tsx"
    deps = {d.strip() for d in match.group(1).split(",")}
    assert deps == {"mode", "raceCd", "teamCd"}
