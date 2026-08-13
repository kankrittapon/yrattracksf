"""Guards against the exact class of bug that broke production history
import: HistoryImportManager building rows from app.decoder.normalize_team/
normalize_wind (which include `raw_runtime`, meant only for the live
collector's in-memory fidelity) and upserting them straight into the cold
archive tables (athlete_readings / wind_readings) - LocalRepository.upsert
derives its INSERT column list from whatever keys are present in the row
dict, so any decoder key without a matching column blows up with
asyncpg.exceptions.UndefinedColumnError on first contact with a real
database, not at review time.

Runs against the real local Postgres (LOCAL_DATABASE_URL/
ARCHIVE_DATABASE_URL); skipped automatically if unreachable, matching the
convention in tests/test_local_metadata.py.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.decoder import normalize_team, normalize_wind
from app.history import ATHLETE_READING_COLUMNS, WIND_READING_COLUMNS, _columns_only
from app.local_metadata import LocalRepository


@pytest.fixture
async def repo():
    settings = Settings()
    repository = LocalRepository(settings)
    await repository.start()
    if not repository.available:
        pytest.skip("no local database configured/reachable for this test run")
    yield repository
    await repository.close()


async def _real_columns(repo: LocalRepository, table: str) -> set[str]:
    rows = await repo.select(
        "information_schema.columns",
        columns="column_name",
        filters={"table_name": f"eq.{table}", "table_schema": "eq.public"},
    )
    return {row["column_name"] for row in rows}


async def test_filtered_wind_row_columns_all_exist_on_wind_readings(repo) -> None:
    real_columns = await _real_columns(repo, "wind_readings")
    row = normalize_wind({"raceCd": "r1", "windInstrumentCd": "w1", "runtime": [0] * 30})
    row["phase"] = "recording"
    filtered = _columns_only({**row, "created_at": "2026-01-01T00:00:00+00:00"}, WIND_READING_COLUMNS)

    assert "raw_runtime" not in filtered
    assert set(filtered).issubset(real_columns), set(filtered) - real_columns


async def test_filtered_athlete_row_columns_all_exist_on_athlete_readings(repo) -> None:
    real_columns = await _real_columns(repo, "athlete_readings")
    row = normalize_team({"raceCd": "r1", "teamCd": "t1", "runtime": [0] * 30})
    row["phase"] = "recording"
    filtered = _columns_only({**row, "created_at": "2026-01-01T00:00:00+00:00"}, ATHLETE_READING_COLUMNS)

    assert "raw_runtime" not in filtered
    assert set(filtered).issubset(real_columns), set(filtered) - real_columns


async def test_unfiltered_normalize_wind_would_have_broken_on_raw_runtime() -> None:
    """Pins the actual regression: without _columns_only, the raw decoder
    output includes a key with no matching archive-table column."""
    row = normalize_wind({"raceCd": "r1", "windInstrumentCd": "w1", "runtime": [0] * 30})
    assert "raw_runtime" in row


async def test_athlete_readings_id_has_a_default(repo) -> None:
    """Regression: athlete_readings.id/wind_readings.id originally had no
    DEFAULT (ArchiveManager always supplied an explicit Supabase-origin id)
    - history-import rows have no such id, so without migrations/
    0001_archive_readings_id_default.sql the insert fails NOT NULL on id
    right after the raw_runtime fix."""
    rows = await repo.select(
        "information_schema.columns",
        columns="column_default",
        filters={"table_name": "eq.athlete_readings", "column_name": "eq.id"},
    )
    assert rows and rows[0]["column_default"] is not None


async def test_wind_readings_id_has_a_default(repo) -> None:
    rows = await repo.select(
        "information_schema.columns",
        columns="column_default",
        filters={"table_name": "eq.wind_readings", "column_name": "eq.id"},
    )
    assert rows and rows[0]["column_default"] is not None


TEST_RACE_CD = "pytest-history-schema-race"


async def test_wind_reading_upsert_is_idempotent_on_retry(repo) -> None:
    """Retrying a failed import must not duplicate rows already written -
    on_conflict is (race_cd, wind_instrument_cd, captured_at_ms), same as
    HistoryImportManager._import_race uses."""
    row = normalize_wind({"raceCd": TEST_RACE_CD, "windInstrumentCd": "w1", "runtime": [0] * 30})
    row["phase"] = "recording"
    filtered = _columns_only({**row, "created_at": "2026-01-01T00:00:00+00:00"}, WIND_READING_COLUMNS)
    filtered["captured_at_ms"] = 12345

    try:
        await repo.upsert_batches("wind_readings", [filtered], "race_cd,wind_instrument_cd,captured_at_ms")
        await repo.upsert_batches("wind_readings", [filtered], "race_cd,wind_instrument_cd,captured_at_ms")

        rows = await repo.select("wind_readings", filters={"race_cd": f"eq.{TEST_RACE_CD}"})
        assert len(rows) == 1
    finally:
        await repo.delete_where("wind_readings", {"race_cd": f"eq.{TEST_RACE_CD}"})
