"""Standalone FastAPI router for Hawkcast → YRAT Extension Bridge v0.3.0.

This remains intentionally separate from the existing SailFish backend.

SECURITY MODEL (v0.3.0, 2026-08-14): Extension -> Bridge is intentionally
TOKENLESS. The browser extension previously carried a manually-configured
HAWKCAST_BRIDGE_TOKEN, which meant a real secret lived inside browser
extension storage, reachable by anything with access to the browser
profile. The bridge now trusts its network position instead of a shared
secret: this router MUST ONLY ever be reachable from a trusted LAN/
Tailscale path (see README.md "Hawkcast Bridge" - :8090 must never be
exposed via Tailscale Funnel or the public internet). If that network
boundary cannot be guaranteed, do not run this service - there is no
application-layer authentication left on these endpoints.

Bridge -> YRAT backend remains authenticated (see _forward_to_yrat below) -
that leg crosses a real trust boundary (this process to the FastAPI
backend holding real race data) and keeps HAWKCAST_YRAT_TOKEN.

Changes in v0.2.1:
- tolerant ingest: accepts a normal batch or a single item and avoids FastAPI 422s
  from harmless envelope shape drift;
- recursively strips Hawkcast token/fbclid query params before memory/archive;
- reports rejected malformed items without rejecting valid telemetry in the same request.

Changes in v0.3.0:
- removed HAWKCAST_BRIDGE_TOKEN / Extension->Bridge auth entirely (network
  isolation is now the sole security boundary for this router - see above);
- added best-effort forwarding of accepted gps items to the YRAT backend's
  authenticated internal ingest endpoint (previously this bridge only
  archived/cached locally and forwarded nothing onward - HAWKCAST_YRAT_URL/
  HAWKCAST_YRAT_TOKEN were already present in the systemd unit but nothing
  in this codebase used them).

Usage:
    from hawkcast_bridge import router as hawkcast_router
    app.include_router(hawkcast_router)

Env:
    HAWKCAST_BRIDGE_ARCHIVE=/var/lib/yrat/hawkcast-bridge.jsonl
    HAWKCAST_YRAT_URL=http://127.0.0.1:8000/internal/hawkcast/ingest
    HAWKCAST_YRAT_TOKEN=<random-secret, must match backend HAWKCAST_INTERNAL_TOKEN>
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

logger = logging.getLogger("hawkcast_bridge")

router = APIRouter(prefix="/api/hawkcast", tags=["hawkcast-bridge"])
ARCHIVE = Path(os.getenv("HAWKCAST_BRIDGE_ARCHIVE", "./data/hawkcast-bridge.jsonl"))
LOCK = threading.Lock()

YRAT_URL = os.getenv("HAWKCAST_YRAT_URL", "")
YRAT_TOKEN = os.getenv("HAWKCAST_YRAT_TOKEN", "")
if not YRAT_URL or not YRAT_TOKEN:
    logger.warning(
        "HAWKCAST_YRAT_URL/HAWKCAST_YRAT_TOKEN not configured - accepted "
        "telemetry will be archived/cached locally only and NOT forwarded "
        "to the YRAT backend. Set both to enable forwarding."
    )
_YRAT_CLIENT = httpx.AsyncClient(timeout=5.0) if YRAT_URL and YRAT_TOKEN else None

latest_gps: dict[str, dict[str, Any]] = {}
rankings_by_heat: dict[int, dict[str, dict[str, Any]]] = {}
known_heats: dict[int, dict[str, Any]] = {}
known_events: dict[int, dict[str, Any]] = {}
last_seen: str | None = None


class BridgeItem(BaseModel):
    bridge_version: int = 1
    source: str = "hawkcast"
    type: str = "unknown"
    event_id: int | None = None
    tenant_id: int | None = None
    heat_id: int | None = None
    page_url: str | None = None
    captured_at: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


def _safe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sanitize_url(raw: str | None) -> str | None:
    if not raw:
        return raw
    try:
        parts = urlsplit(raw)
        if parts.scheme.lower() not in {"http", "https", "ws", "wss"}:
            return raw
        blocked = {"token", "fbclid"}
        query = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in blocked
        ]
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query, doseq=True), parts.fragment)
        )
    except Exception:
        return raw


def _sanitize_value(value: Any, key: str | None = None) -> Any:
    """Sanitize URLs recursively so token-bearing URLs never reach archive/state."""
    if isinstance(value, dict):
        return {str(k): _sanitize_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(v) for v in value]
    if isinstance(value, tuple):
        return [_sanitize_value(v) for v in value]
    if isinstance(value, str):
        lower_key = (key or "").lower()
        if lower_key in {"url", "page_url", "href", "ws_url", "request_url"} or value.startswith(
            ("http://", "https://", "ws://", "wss://")
        ):
            return _sanitize_url(value)
    return value


def _coerce_item(raw: Any) -> BridgeItem | None:
    if not isinstance(raw, dict):
        return None

    data = raw.get("data")
    if not isinstance(data, dict):
        data = {} if data is None else {"value": data}

    item = BridgeItem(
        bridge_version=_safe_int(raw.get("bridge_version")) or 1,
        source="hawkcast",
        type=str(raw.get("type") or "unknown"),
        event_id=_safe_int(raw.get("event_id")),
        tenant_id=_safe_int(raw.get("tenant_id")),
        heat_id=_safe_int(raw.get("heat_id")),
        page_url=_sanitize_url(str(raw.get("page_url"))) if raw.get("page_url") else None,
        captured_at=str(raw.get("captured_at")) if raw.get("captured_at") else None,
        data=_sanitize_value(data),
    )
    return item


async def _forward_to_yrat(items: list[BridgeItem]) -> None:
    """Best-effort forward of accepted gps items to the YRAT backend's
    authenticated internal ingest endpoint. Never raises into the caller -
    the extension's ingest response must succeed regardless of whether the
    YRAT backend is reachable (mirrors the resilience principle used
    throughout the rest of this codebase: a downstream outage must not
    break the upstream write path). Only 'gps' items carry the fields
    backend/app/hawkcast.py's _normalize() needs (event_id/heat_id/
    athlete) - other item types (ranking, heat_discovered, event_snapshot)
    exist only for this bridge's own local state and are not forwarded.
    """
    if _YRAT_CLIENT is None or not items:
        return
    payload_items = []
    for item in items:
        if item.type != "gps":
            continue
        device_id = str(item.data.get("device_id") or "")
        if not device_id:
            continue
        row = item.model_dump()
        heat_id = item.heat_id
        row["athlete"] = rankings_by_heat.get(heat_id, {}).get(device_id) if heat_id else None
        payload_items.append(row)
    if not payload_items:
        return
    try:
        response = await _YRAT_CLIENT.post(
            YRAT_URL,
            json={"items": payload_items},
            headers={"X-Hawkcast-Internal-Token": YRAT_TOKEN},
        )
        if response.status_code >= 400:
            logger.warning("YRAT forward rejected batch: HTTP %s", response.status_code)
    except Exception as exc:
        logger.warning("YRAT forward failed: %s", exc)


def _archive(items: list[BridgeItem]) -> None:
    if not items:
        return
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    with LOCK, ARCHIVE.open("a", encoding="utf-8") as f:
        for item in items:
            clean = _sanitize_value(item.model_dump())
            f.write(json.dumps(clean, ensure_ascii=False, separators=(",", ":")) + "\n")


def _remember_event(item: BridgeItem) -> None:
    if not item.event_id:
        return
    old = known_events.get(item.event_id, {})
    title = item.data.get("title") if item.type == "event_snapshot" else None
    known_events[item.event_id] = {
        **old,
        "event_id": item.event_id,
        "title": title or old.get("title") or f"Event {item.event_id}",
        "tenant_id": item.tenant_id or old.get("tenant_id"),
        "last_seen": item.captured_at or old.get("last_seen"),
    }


def _consume(item: BridgeItem) -> None:
    global last_seen
    last_seen = datetime.now(timezone.utc).isoformat()
    _remember_event(item)

    if item.type == "gps":
        device_id = str(item.data.get("device_id") or "")
        if device_id:
            row = _sanitize_value(item.model_dump())
            heat_id = item.heat_id
            if heat_id and heat_id in rankings_by_heat:
                row["athlete"] = rankings_by_heat[heat_id].get(device_id)
            latest_gps[device_id] = row
            if heat_id:
                known_heats[heat_id] = {
                    **known_heats.get(heat_id, {}),
                    "event_id": item.event_id,
                    "tenant_id": item.tenant_id,
                    "last_gps_at": item.captured_at,
                }

    elif item.type == "ranking" and item.heat_id:
        mapping: dict[str, dict[str, Any]] = {}
        for athlete in item.data.get("ranklist") or []:
            if not isinstance(athlete, dict):
                continue
            device_id = athlete.get("device_id")
            if device_id is not None:
                mapping[str(device_id)] = _sanitize_value(athlete)
        rankings_by_heat[item.heat_id] = mapping
        known_heats[item.heat_id] = {
            **known_heats.get(item.heat_id, {}),
            "event_id": item.event_id,
            "tenant_id": item.tenant_id,
            "last_ranking_at": item.captured_at,
            "athletes": len(mapping),
        }
        for device_id, row in latest_gps.items():
            if row.get("heat_id") == item.heat_id:
                row["athlete"] = mapping.get(device_id)

    elif item.type == "heat_discovered":
        heat_id = item.heat_id or _safe_int(item.data.get("heat_id"))
        if heat_id:
            known_heats[heat_id] = {
                **known_heats.get(heat_id, {}),
                "event_id": item.event_id,
                "tenant_id": item.tenant_id or known_heats.get(heat_id, {}).get("tenant_id"),
                "discovered_at": item.captured_at,
                "via": item.data.get("via"),
            }


@router.post("/ingest")
async def ingest(
    request: Request,
) -> dict[str, Any]:
    """Tolerant bridge endpoint.

    Accepts either:
      {"bridge_version": 1, "items": [ ... ]}
    or a single BridgeItem-shaped object.

    Invalid individual items are counted as rejected while valid items continue.
    This deliberately prevents harmless extension envelope drift from producing 422.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON: {exc}") from exc

    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        raw_items = payload["items"]
    elif isinstance(payload, dict):
        raw_items = [payload]
    else:
        raise HTTPException(status_code=400, detail="body must be an object or batch with items[]")

    accepted: list[BridgeItem] = []
    rejected = 0
    for raw in raw_items[:500]:
        item = _coerce_item(raw)
        if item is None:
            rejected += 1
            continue
        accepted.append(item)

    for item in accepted:
        _consume(item)
    _archive(accepted)
    if _YRAT_CLIENT is not None:
        # Fire-and-forget: must never delay or fail the extension's
        # response (which only reflects local accept/reject counts).
        asyncio.create_task(_forward_to_yrat(accepted))

    return {
        "ok": True,
        "accepted": len(accepted),
        "rejected": rejected,
        "last_seen": last_seen,
    }


@router.get("/status")
def status() -> dict[str, Any]:
    return {
        "ok": True,
        "last_seen": last_seen,
        "devices": len(latest_gps),
        "matched_devices": sum(1 for row in latest_gps.values() if row.get("athlete")),
        "events": sorted(known_events),
        "heats": sorted(known_heats),
        "archive": str(ARCHIVE),
        "bridge_version": "0.3.0",
    }


@router.get("/events")
def events() -> dict[str, Any]:
    return {"events": [known_events[k] for k in sorted(known_events, reverse=True)]}


@router.get("/heats")
def heats(
    event_id: int | None = None,
) -> dict[str, Any]:
    rows = [
        dict(v, heat_id=k)
        for k, v in known_heats.items()
        if event_id is None or v.get("event_id") == event_id
    ]
    rows.sort(key=lambda x: x["heat_id"], reverse=True)
    return {"heats": rows}


@router.get("/latest")
def latest() -> dict[str, Any]:
    return {
        "last_seen": last_seen,
        "events": known_events,
        "heats": known_heats,
        "gps": list(latest_gps.values()),
    }


@router.get("/live/{heat_id}")
def live(
    heat_id: int,
    matched_only: bool = True,
) -> dict[str, Any]:
    rows = [row for row in latest_gps.values() if row.get("heat_id") == heat_id]
    if matched_only:
        rows = [row for row in rows if row.get("athlete") is not None]
    return {"heat_id": heat_id, "last_seen": last_seen, "devices": len(rows), "gps": rows}


@router.get("/ranking/{heat_id}")
def ranking(
    heat_id: int,
) -> dict[str, Any]:
    mapping = rankings_by_heat.get(heat_id, {})
    rows = list(mapping.values())
    rows.sort(key=lambda x: x.get("rank") if isinstance(x.get("rank"), int) else 999999)
    return {"heat_id": heat_id, "athletes": len(rows), "ranking": rows}
