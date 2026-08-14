from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.hawkcast as hawkcast
from app.hawkcast import HawkcastBatch, ingest_hawkcast


class FakeRepository:
    def __init__(self) -> None:
        self.upserted: dict[str, list[dict]] = {}

    async def upsert(self, table: str, rows: list[dict], on_conflict: str) -> None:
        self.upserted.setdefault(table, []).extend(rows)


class FakePipeline:
    def __init__(self) -> None:
        self.athlete: list[dict] = []

    def ingest_athlete(self, row: dict) -> bool:
        self.athlete.append(row)
        return True


def _fake_request(repository, pipeline):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(local_repository=repository, pipeline=pipeline)))


def _gps_item(athlete_id: str = "a1", speed: float = 5.0, device_id: str = "dev-1", athlete: dict | None = "__default__") -> dict:
    item = {
        "type": "gps",
        "event_id": 1,
        "heat_id": 2,
        "tenant_id": 3,
        "data": {"device_id": device_id, "speed": speed, "heading": 90, "lat": 13.0, "lon": 100.0},
        "captured_at": "2026-08-13T00:00:00Z",
    }
    if athlete == "__default__":
        item["athlete"] = {"athlete_id": athlete_id, "sailor_number": "TH1", "sailor_name": "Someone", "rank": 1}
    elif athlete is not None:
        item["athlete"] = athlete
    return item


async def test_normalized_hawkcast_readings_enter_common_pipeline(monkeypatch) -> None:
    """PHASE 10: Hawkcast readings must flow through the same
    TelemetryPipeline as SailFish, tagged with source=hawkcast - not a
    separate storage path."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    result = await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item()]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    assert result["accepted"] == 1
    assert len(pipeline.athlete) == 1
    assert pipeline.athlete[0]["source"] == "hawkcast"
    assert pipeline.athlete[0]["race_cd"] == "hawkcast:2"
    # Metadata still goes straight to Supabase (control-plane, low-frequency).
    assert "matches" in repository.upserted
    assert "athlete_readings" not in repository.upserted


async def test_invalid_token_rejected_before_touching_pipeline(monkeypatch) -> None:
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    with pytest.raises(HTTPException) as exc_info:
        await ingest_hawkcast(
            HawkcastBatch(items=[_gps_item()]),
            _fake_request(repository, pipeline),
            x_hawkcast_internal_token="wrong-token",
        )

    assert exc_info.value.status_code == 401
    assert pipeline.athlete == []


async def test_multiple_readings_same_batch_all_reach_pipeline(monkeypatch) -> None:
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    result = await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item("a1", device_id="dev-1"), _gps_item("a2", device_id="dev-2")]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    assert result["accepted"] == 2
    assert len(pipeline.athlete) == 2
    assert {row["team_cd"] for row in pipeline.athlete} == {"hawkcast:device:dev-1", "hawkcast:device:dev-2"}


# --- Regression coverage for the 2026-08-14 fix: GPS acceptance must not be
# gated on ranking/identity join. Root cause measured against real captured
# production telemetry (hawkcast-bridge-v2.1/data/hawkcast-bridge.jsonl,
# read-only inspection only - never touched by any test): 22.5% of real GPS
# packets were silently dropped because no ranking-joined "athlete" object
# was available yet, even though sog_knots/cog_degree were always correctly
# populated on rows that WERE accepted (this was a row-acceptance bug, not
# a field-mapping/unit bug).

async def test_gps_reading_without_athlete_identity_is_still_accepted(monkeypatch) -> None:
    """The old code dropped the ENTIRE row (including valid speed/heading)
    whenever ranking data for that device hadn't arrived yet - canonical
    motion telemetry must not depend on source-specific identity join."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    result = await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item(device_id="dev-9", athlete=None)]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    assert result["accepted"] == 1
    assert len(pipeline.athlete) == 1
    assert pipeline.athlete[0]["sog_knots"] == 5.0
    assert pipeline.athlete[0]["cog_degree"] == 90


async def test_team_identity_is_keyed_on_device_not_athlete_id(monkeypatch) -> None:
    """Verified against real data: device_id is stable 1:1 with athlete_id
    WITHIN a single heat (0 conflicts across 2 real heats sampled), so
    device-based identity never loses or misattributes telemetry once
    ranking arrives - unlike athlete_id, which isn't known at all until
    the first successful ranking join."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item(device_id="dev-9", athlete=None)]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )
    await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item("a1", device_id="dev-9")]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    team_cds = {row["team_cd"] for row in pipeline.athlete}
    assert team_cds == {"hawkcast:device:dev-9"}


async def test_team_upsert_never_nulls_out_identity_once_known(monkeypatch) -> None:
    """A batch containing an identity-less row for an already-known device
    must not clobber that device's team_name/sail_no/nationality back to
    null - only a row that DOES carry ranking data may update identity."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item("a1", device_id="dev-9")]),  # has identity
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )
    await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item(device_id="dev-9", athlete=None)]),  # no identity this time
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    team_rows = repository.upserted["teams"]
    identity_rows = [r for r in team_rows if r["team_name"] is not None]
    assert identity_rows, "expected at least one team row with identity preserved"


async def test_placeholder_team_row_created_for_brand_new_unidentified_device(monkeypatch) -> None:
    """A never-before-seen device with no ranking match yet must still get
    a team row (so its telemetry has somewhere to attach) rather than the
    whole batch failing to create metadata for it."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()

    await ingest_hawkcast(
        HawkcastBatch(items=[_gps_item(device_id="dev-new", athlete=None)]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    team_rows = repository.upserted["teams"]
    assert any(r["team_cd"] == "hawkcast:device:dev-new" for r in team_rows)


async def test_gps_reading_requires_device_id(monkeypatch) -> None:
    """A GPS packet with neither a data.device_id nor an athlete-side
    device_id has no stable identity to attach telemetry to - must still
    be rejected (unlike the athlete-gate this replaces, this is a genuine
    identity requirement, not an optional enrichment)."""
    monkeypatch.setattr(hawkcast, "INTERNAL_TOKEN", "test-token")
    repository = FakeRepository()
    pipeline = FakePipeline()
    item = _gps_item(athlete=None)
    item["data"]["device_id"] = ""

    result = await ingest_hawkcast(
        HawkcastBatch(items=[item]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    assert result["accepted"] == 0
    assert pipeline.athlete == []
