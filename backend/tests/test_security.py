"""Coverage for the post-Tailscale security model.

The old require_tailnet_source gate is gone (it trusted a client-supplied
X-Forwarded-For value, which became spoofable the moment traffic moved off
the tailnet). What remains: Firebase verification as the single authority,
UID-keyed limits for authenticated routes, and honest global-bucket
circuit breakers for the routes that have no verified identity yet
(session minting, HawkCast ingest).
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.security import (
    auth_session_rate_limit,
    hawkcast_ingest_rate_limit,
)


def _fake_request():
    return SimpleNamespace(headers={}, client=SimpleNamespace(host="9.9.9.9"), state=SimpleNamespace())


async def test_auth_session_limiter_trips_as_global_bucket() -> None:
    limiter = auth_session_rate_limit
    limiter._requests.clear()
    request = _fake_request()
    for _ in range(60):
        await limiter(request)
    with pytest.raises(HTTPException) as exc_info:
        await limiter(request)
    assert exc_info.value.status_code == 429
    limiter._requests.clear()


async def test_hawkcast_ingest_limiter_trips_as_global_bucket() -> None:
    limiter = hawkcast_ingest_rate_limit
    limiter._requests.clear()
    request = _fake_request()
    for _ in range(120):
        await limiter(request)
    with pytest.raises(HTTPException) as exc_info:
        await limiter(request)
    assert exc_info.value.status_code == 429
    limiter._requests.clear()


def test_tailnet_gate_is_fully_removed() -> None:
    import app.main as main_module
    import app.security as security_module

    assert not hasattr(security_module, "require_tailnet_source")
    assert not hasattr(security_module, "TAILSCALE_CGNAT")
    for route in main_module.app.routes:
        dependencies = getattr(route, "dependencies", None) or []
        names = {getattr(dep.dependency, "__name__", "") for dep in dependencies}
        assert "require_tailnet_source" not in names
