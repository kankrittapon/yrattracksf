from __future__ import annotations

import hmac
import os
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/internal/hawkcast", tags=["hawkcast-internal"])

INTERNAL_TOKEN = os.getenv("HAWKCAST_INTERNAL_TOKEN", "")


class HawkcastBatch(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


def _check_token(received: str | None) -> None:
    if not INTERNAL_TOKEN:
        raise HTTPException(status_code=503, detail="HAWKCAST_INTERNAL_TOKEN is not configured")
    if not received or not hmac.compare_digest(received, INTERNAL_TOKEN):
        raise HTTPException(status_code=401, detail="invalid hawkcast internal token")


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _iso_to_ms(value: Any) -> int:
    if value:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return int(dt.timestamp() * 1000)
        except (TypeError, ValueError):
            pass
    return int(datetime.now(UTC).timestamp() * 1000)


def _nationality(sail_no: str | None) -> str | None:
    if not sail_no:
        return None
    first = sail_no.strip().split(" ", 1)[0]
    return first or None


def _normalize(item: dict[str, Any]) -> dict[str, Any] | None:
    if str(item.get("type") or "") != "gps":
        return None

    event_id = _as_int(item.get("event_id"))
    heat_id = _as_int(item.get("heat_id"))
    tenant_id = _as_int(item.get("tenant_id"))
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    athlete = item.get("athlete") if isinstance(item.get("athlete"), dict) else None

    if event_id is None or heat_id is None or athlete is None:
        return None

    athlete_id = athlete.get("athlete_id")
    device_id = str(data.get("device_id") or athlete.get("device_id") or "").strip()
    if athlete_id in (None, "") or not device_id:
        return None

    sail_no = str(athlete.get("sailor_number") or "").strip() or None
    team_name = str(athlete.get("sailor_name") or "").strip() or None
    captured_at_ms = _iso_to_ms(item.get("captured_at"))

    return {
        "event_id": event_id,
        "heat_id": heat_id,
        "tenant_id": tenant_id,
        "match_cd": f"hawkcast:{event_id}",
        "level_cd": f"hawkcast:{event_id}:default",
        "race_cd": f"hawkcast:{heat_id}",
        "team_cd": f"hawkcast:{athlete_id}",
        "device_cd": device_id,
        "team_name": team_name,
        "sail_no": sail_no,
        "nationality": _nationality(sail_no),
        "captured_at_ms": captured_at_ms,
        "received_at_ms": int(datetime.now(UTC).timestamp() * 1000),
        "sog_knots": _as_float(data.get("speed")),
        "cog_degree": _as_float(data.get("heading")),
        "latitude": _as_float(data.get("lat")),
        "longitude": _as_float(data.get("lon")),
        "rank": _as_int(athlete.get("rank")),
        "raw": {
            "source": "hawkcast",
            "event_id": event_id,
            "heat_id": heat_id,
            "tenant_id": tenant_id,
            "gps_time": data.get("gps_time"),
            "speed_5s": data.get("speed_5s"),
            "speed_10s": data.get("speed_10s"),
            "rank": _as_int(athlete.get("rank")),
            "rem_dist": athlete.get("rem_dist"),
            "rem_dist_km": athlete.get("rem_dist_km"),
            "lap": athlete.get("lap"),
            "is_goal": athlete.get("is_goal"),
        },
    }


@router.post("/ingest")
async def ingest_hawkcast(
    body: HawkcastBatch,
    request: Request,
    x_hawkcast_internal_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_token(x_hawkcast_internal_token)
    repository = request.app.state.local_repository
    pipeline = request.app.state.pipeline

    normalized = [row for raw in body.items[:1000] if (row := _normalize(raw)) is not None]
    if not normalized:
        return {"ok": True, "accepted": 0, "ignored": len(body.items)}

    # Foreign-key parents first. All IDs are namespaced so they cannot collide with SailFish IDs.
    matches: dict[str, dict[str, Any]] = {}
    classes: dict[str, dict[str, Any]] = {}
    races: dict[str, dict[str, Any]] = {}
    teams: dict[tuple[str, str], dict[str, Any]] = {}
    devices: dict[tuple[str, str], dict[str, Any]] = {}
    readings: list[dict[str, Any]] = []

    now_iso = datetime.now(UTC).isoformat()

    for row in normalized:
        match_cd = row["match_cd"]
        level_cd = row["level_cd"]
        race_cd = row["race_cd"]
        team_cd = row["team_cd"]
        device_cd = row["device_cd"]

        matches[match_cd] = {
            "match_cd": match_cd,
            "name": f"Hawkcast Event {row['event_id']}",
            "synced_at": now_iso,
            "raw_metadata": {
                "source": "hawkcast",
                "event_id": row["event_id"],
                "tenant_id": row["tenant_id"],
            },
        }
        classes[level_cd] = {
            "level_cd": level_cd,
            "match_cd": match_cd,
            "name": "Hawkcast",
            "raw_metadata": {"source": "hawkcast"},
        }
        races[race_cd] = {
            "race_cd": race_cd,
            "match_cd": match_cd,
            "level_cd": level_cd,
            "name": f"Heat {row['heat_id']}",
            "rounds": str(row["heat_id"]),
            "sailfish_status": "50",
            "raw_metadata": {
                "source": "hawkcast",
                "event_id": row["event_id"],
                "heat_id": row["heat_id"],
                "tenant_id": row["tenant_id"],
            },
            "updated_at": now_iso,
        }
        teams[(race_cd, team_cd)] = {
            "race_cd": race_cd,
            "team_cd": team_cd,
            "team_name": row["team_name"],
            "sail_no": row["sail_no"],
            "nationality": row["nationality"],
            "device_cd": device_cd,
            "raw_metadata": {
                "source": "hawkcast",
                "athlete_id": team_cd.removeprefix("hawkcast:"),
                "rank": row["rank"],
            },
        }
        devices[(race_cd, device_cd)] = {
            "race_cd": race_cd,
            "device_cd": device_cd,
            "device_type": "hawkcast_gps",
            "first_seen_at": now_iso,
            "last_seen_at": now_iso,
            "raw_metadata": {"source": "hawkcast"},
        }
        readings.append({
            "race_cd": race_cd,
            "team_cd": team_cd,
            "team_name": row["team_name"],
            "sail_no": row["sail_no"],
            "device_cd": device_cd,
            "nationality": row["nationality"],
            "source": "hawkcast",
            "captured_at_ms": row["captured_at_ms"],
            "received_at_ms": row["received_at_ms"],
            "sog_knots": row["sog_knots"],
            "cog_degree": row["cog_degree"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "rank": row["rank"],
            "phase": "recording",
        })

    # Metadata (control-plane, low-frequency) still goes straight to
    # Supabase. Readings (high-frequency) go through the same common
    # telemetry pipeline SailFish uses - local Postgres first, coalesced
    # live-state publish to Supabase (planned.md telemetry refactor,
    # PHASE 10: shared pipeline, source field distinguishes origin).
    await repository.upsert("matches", list(matches.values()), "match_cd")
    await repository.upsert("race_classes", list(classes.values()), "level_cd")
    await repository.upsert("races", list(races.values()), "race_cd")
    await repository.upsert("teams", list(teams.values()), "race_cd,team_cd")
    await repository.upsert("devices", list(devices.values()), "race_cd,device_cd,device_type")
    for reading in readings:
        pipeline.ingest_athlete(reading)

    return {
        "ok": True,
        "accepted": len(readings),
        "ignored": len(body.items) - len(normalized),
        "races": sorted(races),
    }
