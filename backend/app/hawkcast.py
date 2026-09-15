from __future__ import annotations

import hmac
import os
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .security import hawkcast_ingest_rate_limit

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
    """Canonical GPS/motion telemetry (lat/lon/speed/heading/captured_at) is
    self-sufficient - it must not be gated on ranking/identity data being
    available yet. Ranking broadcasts (sail number, display name,
    nationality, rank) are a separate, source-specific, asynchronously-
    arriving enrichment, not a precondition for recording a valid GPS
    reading.

    This used to require `athlete is not None` (the ranking-joined
    identity object the bridge attaches, see hawkcast-bridge-v2.1/
    hawkcast_bridge.py's rankings_by_heat) before accepting ANY row -
    measured against real captured production telemetry (2026-08-14,
    109,502 real gps packets), that dropped 24,693 rows (22.5%) outright,
    and any device whose first ranking broadcast simply hadn't arrived yet
    got zero telemetry recorded at all (explains "athlete shows in the
    roster with COG/Speed stuck at --": the athlete's roster entry came
    from an earlier successful join, but is not receiving any further
    updates because every subsequent GPS ping for that device keeps
    missing the join and silently dropping - the accepted-row values
    themselves were never null; sog_knots/cog_degree were 100% populated
    on the 84,809 accepted rows in the same sample, so this was purely a
    row-acceptance bug, not a field-mapping/unit bug).

    Fix: accept the GPS row regardless, and key team identity on
    device_id (verified stable 1:1 with athlete_id WITHIN a single heat in
    real data - device_id is only ever reused for a different athlete
    ACROSS different heats, e.g. a shared rental GPS tracker fleet
    reassigned between races, and race_cd already scopes by heat_id) so
    telemetry for a not-yet-ranked device is never lost or misattributed
    once ranking does arrive.
    """
    if str(item.get("type") or "") != "gps":
        return None

    event_id = _as_int(item.get("event_id"))
    heat_id = _as_int(item.get("heat_id"))
    tenant_id = _as_int(item.get("tenant_id"))
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    athlete = item.get("athlete") if isinstance(item.get("athlete"), dict) else None

    device_id = str(data.get("device_id") or (athlete or {}).get("device_id") or "").strip()
    if event_id is None or heat_id is None or not device_id:
        return None

    sail_no = str(athlete.get("sailor_number") or "").strip() or None if athlete else None
    team_name = str(athlete.get("sailor_name") or "").strip() or None if athlete else None
    rank = _as_int(athlete.get("rank")) if athlete else None
    captured_at_ms = _iso_to_ms(item.get("captured_at"))

    return {
        "event_id": event_id,
        "heat_id": heat_id,
        "tenant_id": tenant_id,
        "match_cd": f"hawkcast:{event_id}",
        "level_cd": f"hawkcast:{event_id}:default",
        "race_cd": f"hawkcast:{heat_id}",
        "team_cd": f"hawkcast:device:{device_id}",
        "device_cd": device_id,
        "team_name": team_name,
        "sail_no": sail_no,
        "nationality": _nationality(sail_no),
        "has_identity": athlete is not None,
        "captured_at_ms": captured_at_ms,
        "received_at_ms": int(datetime.now(UTC).timestamp() * 1000),
        "sog_knots": _as_float(data.get("speed")),
        "cog_degree": _as_float(data.get("heading")),
        "latitude": _as_float(data.get("lat")),
        "longitude": _as_float(data.get("lon")),
        "rank": rank,
        "raw": {
            "source": "hawkcast",
            "event_id": event_id,
            "heat_id": heat_id,
            "tenant_id": tenant_id,
            "athlete_id": (athlete or {}).get("athlete_id"),
            "gps_time": data.get("gps_time"),
            "speed_5s": data.get("speed_5s"),
            "speed_10s": data.get("speed_10s"),
            "rank": rank,
            "rem_dist": (athlete or {}).get("rem_dist"),
            "rem_dist_km": (athlete or {}).get("rem_dist_km"),
            "lap": (athlete or {}).get("lap"),
            "is_goal": (athlete or {}).get("is_goal"),
        },
    }


@router.post("/ingest", dependencies=[Depends(hawkcast_ingest_rate_limit)])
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
        # Only overwrite team identity (name/sail_no/nationality) when this
        # row actually carries a ranking-joined athlete - a row without
        # one (has_identity=False) must never clobber identity already
        # known from an earlier row in this same batch (or, via upsert,
        # from an earlier ingest call) with nulls. A brand-new device with
        # no identity yet still gets a placeholder row so its telemetry
        # has somewhere to attach - upsert() fills in identity once a
        # ranking-carrying row arrives, without ever nulling it back out
        # within this batch.
        existing_team = teams.get((race_cd, team_cd))
        if row["has_identity"] or existing_team is None:
            teams[(race_cd, team_cd)] = {
                "race_cd": race_cd,
                "team_cd": team_cd,
                "team_name": row["team_name"],
                "sail_no": row["sail_no"],
                "nationality": row["nationality"],
                "device_cd": device_cd,
                "raw_metadata": {
                    "source": "hawkcast",
                    "athlete_id": row["raw"].get("athlete_id"),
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
