"""Coverage for the tokenless Extension->Bridge migration (2026-08-14).

Root cause of the change: the extension previously carried a manually
configured HAWKCAST_BRIDGE_TOKEN in chrome.storage.local - a real secret
living inside browser extension storage. The bridge now trusts its
network position (Tailscale/LAN-only, never Funnel/public) instead of a
shared secret with the extension. Bridge->Backend (HAWKCAST_YRAT_TOKEN)
remains authenticated - that leg crosses a real trust boundary.

Run with:
    cd hawkcast-bridge-v2.1 && .venv/bin/python -m pytest -q
"""

from __future__ import annotations

import importlib
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _fresh_bridge_module(monkeypatch, tmp_path, *, yrat_url: str = "", yrat_token: str = ""):
    # Never point this at the real default archive path (data/hawkcast-
    # bridge.jsonl) - that file holds real archived competition telemetry
    # from a prior live HawkCast session and must never be touched by tests.
    monkeypatch.setenv("HAWKCAST_BRIDGE_ARCHIVE", str(tmp_path / "test-archive.jsonl"))
    monkeypatch.setenv("HAWKCAST_YRAT_URL", yrat_url)
    monkeypatch.setenv("HAWKCAST_YRAT_TOKEN", yrat_token)
    monkeypatch.delenv("HAWKCAST_BRIDGE_TOKEN", raising=False)
    sys.modules.pop("hawkcast_bridge", None)
    import hawkcast_bridge  # noqa: PLC0415
    return hawkcast_bridge


def _client(module) -> TestClient:
    app = FastAPI()
    app.include_router(module.router)
    return TestClient(app)


def test_module_imports_without_any_bridge_token_env_var(monkeypatch, tmp_path) -> None:
    """The old module raised RuntimeError at import time if
    HAWKCAST_BRIDGE_TOKEN was unset - that requirement must be gone
    entirely now, not just relaxed."""
    monkeypatch.delenv("HAWKCAST_BRIDGE_TOKEN", raising=False)
    module = _fresh_bridge_module(monkeypatch, tmp_path)
    assert not hasattr(module, "TOKEN")


def test_ingest_succeeds_with_no_token_header_at_all(monkeypatch, tmp_path) -> None:
    module = _fresh_bridge_module(monkeypatch, tmp_path)
    client = _client(module)

    response = client.post(
        "/api/hawkcast/ingest",
        json={
            "bridge_version": 1,
            "items": [{
                "type": "gps", "event_id": 1, "heat_id": 2,
                "data": {"device_id": "d1", "lat": 1, "lon": 2, "speed": 3, "heading": 4},
            }],
        },
    )

    assert response.status_code == 200
    assert response.json()["accepted"] == 1


def test_status_endpoint_succeeds_with_no_token_header(monkeypatch, tmp_path) -> None:
    module = _fresh_bridge_module(monkeypatch, tmp_path)
    client = _client(module)

    response = client.get("/api/hawkcast/status")

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_bridge_token_header_is_accepted_but_never_checked(monkeypatch, tmp_path) -> None:
    """A stale extension still sending the old header must not be broken -
    the header is simply ignored now, never validated."""
    module = _fresh_bridge_module(monkeypatch, tmp_path)
    client = _client(module)

    response = client.post(
        "/api/hawkcast/ingest",
        json={"bridge_version": 1, "items": []},
        headers={"X-Hawkcast-Bridge-Token": "anything-at-all"},
    )

    assert response.status_code == 200


async def test_forward_to_yrat_sends_internal_token_header(monkeypatch, tmp_path) -> None:
    """Bridge->Backend must remain authenticated even though
    Extension->Bridge no longer is."""
    module = _fresh_bridge_module(monkeypatch, tmp_path, yrat_url="http://backend.example/internal/hawkcast/ingest", yrat_token="secret-token-value")
    assert module._YRAT_CLIENT is not None

    captured = {}

    class FakeResponse:
        status_code = 200

    async def fake_post(url, json=None, headers=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return FakeResponse()

    monkeypatch.setattr(module._YRAT_CLIENT, "post", fake_post)

    item = module.BridgeItem(
        type="gps", event_id=1, heat_id=2,
        data={"device_id": "d1", "lat": 1, "lon": 2, "speed": 3, "heading": 4},
    )
    await module._forward_to_yrat([item])

    assert captured["url"] == "http://backend.example/internal/hawkcast/ingest"
    assert captured["headers"] == {"X-Hawkcast-Internal-Token": "secret-token-value"}
    assert captured["json"]["items"][0]["data"]["device_id"] == "d1"


async def test_forward_to_yrat_never_raises_when_backend_unreachable(monkeypatch, tmp_path) -> None:
    """A downstream YRAT backend outage must never break the extension's
    ingest response - forwarding is strictly best-effort."""
    module = _fresh_bridge_module(monkeypatch, tmp_path, yrat_url="http://backend.example/internal/hawkcast/ingest", yrat_token="secret-token-value")

    async def fake_post(*args, **kwargs):
        raise ConnectionError("backend down")

    monkeypatch.setattr(module._YRAT_CLIENT, "post", fake_post)

    item = module.BridgeItem(
        type="gps", event_id=1, heat_id=2,
        data={"device_id": "d1", "lat": 1, "lon": 2, "speed": 3, "heading": 4},
    )
    await module._forward_to_yrat([item])  # must not raise


def test_forwarding_disabled_when_yrat_env_vars_unset(monkeypatch, tmp_path) -> None:
    module = _fresh_bridge_module(monkeypatch, tmp_path, yrat_url="", yrat_token="")
    assert module._YRAT_CLIENT is None


def test_no_yrat_token_ever_sent_to_extension_responses(monkeypatch, tmp_path) -> None:
    """The extension must never learn HAWKCAST_YRAT_TOKEN - it isn't part
    of any response payload the extension reads."""
    module = _fresh_bridge_module(monkeypatch, tmp_path, yrat_url="http://backend.example/ingest", yrat_token="must-not-leak")
    client = _client(module)

    response = client.post("/api/hawkcast/ingest", json={"bridge_version": 1, "items": []})

    assert "must-not-leak" not in response.text
