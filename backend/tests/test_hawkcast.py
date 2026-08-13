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


def _gps_item(athlete_id: str = "a1", speed: float = 5.0) -> dict:
    return {
        "type": "gps",
        "event_id": 1,
        "heat_id": 2,
        "tenant_id": 3,
        "data": {"device_id": "dev-1", "speed": speed, "heading": 90, "lat": 13.0, "lon": 100.0},
        "athlete": {"athlete_id": athlete_id, "sailor_number": "TH1", "sailor_name": "Someone", "rank": 1},
        "captured_at": "2026-08-13T00:00:00Z",
    }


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
        HawkcastBatch(items=[_gps_item("a1"), _gps_item("a2")]),
        _fake_request(repository, pipeline),
        x_hawkcast_internal_token="test-token",
    )

    assert result["accepted"] == 2
    assert len(pipeline.athlete) == 2
