"""Real-database tests for app.local_metadata.LocalRepository.

Unlike most backend tests (which fake out the DB layer), these run against
the actual local Postgres (LOCAL_DATABASE_URL / ARCHIVE_DATABASE_URL) -
LocalRepository's whole job is generating correct SQL from PostgREST-style
filter strings, which is exactly the kind of thing that looks right in a
code review and then breaks on first contact with a real asyncpg
connection (see the boolean/timestamp bugs these tests pin down, found by
running the real container against Supabase-down + real local Postgres).

Skipped automatically if no local database is configured/reachable.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.local_metadata import LocalRepository

TEST_MATCH_CD = "pytest-local-metadata-match"


@pytest.fixture
async def repo():
    settings = Settings()
    repository = LocalRepository(settings)
    await repository.start()
    if not repository.available:
        pytest.skip("no local database configured/reachable for this test run")
    yield repository
    await repository.delete_where("matches", {"match_cd": f"eq.{TEST_MATCH_CD}"})
    await repository.close()


async def test_boolean_eq_filter_does_not_raise(repo) -> None:
    """Regression: asyncpg rejects a Python str for a boolean column -
    `is_public: "eq.true"` (the PostgREST convention every caller in this
    codebase uses) used to crash tracker.py's poll_once() every cycle."""
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD, "is_public": True}], "match_cd")

    rows = await repo.select("matches", filters={"is_public": "eq.true", "match_cd": f"eq.{TEST_MATCH_CD}"})

    assert len(rows) == 1
    assert rows[0]["is_public"] is True


async def test_boolean_eq_false_filter_excludes_row(repo) -> None:
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD, "is_public": True}], "match_cd")

    rows = await repo.select("matches", filters={"is_public": "eq.false", "match_cd": f"eq.{TEST_MATCH_CD}"})

    assert rows == []


async def test_update_with_iso_timestamp_string_does_not_raise(repo) -> None:
    """Regression: update() values pass ISO-formatted strings (matching
    Repository's REST/JSON convention, e.g. history.py's
    `datetime.now(UTC).isoformat()`) - asyncpg rejects a plain string for
    a timestamptz column without conversion to a real datetime first."""
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD}], "match_cd")
    iso_now = datetime.now(UTC).isoformat()

    await repo.update("matches", {"synced_at": iso_now}, {"match_cd": TEST_MATCH_CD})

    rows = await repo.select("matches", filters={"match_cd": f"eq.{TEST_MATCH_CD}"})
    assert rows[0]["synced_at"] is not None


async def test_upsert_with_only_conflict_column_does_not_raise(repo) -> None:
    """Regression: upserting a row whose only column is the conflict key
    itself produced invalid SQL (`do update set match_cd` with no
    `= excluded.match_cd`) - must degrade to `do nothing`, not crash."""
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD}], "match_cd")
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD}], "match_cd")  # repeat, must not raise

    rows = await repo.select("matches", filters={"match_cd": f"eq.{TEST_MATCH_CD}"})
    assert len(rows) == 1


async def test_in_filter_with_multiple_values(repo) -> None:
    await repo.upsert("matches", [{"match_cd": TEST_MATCH_CD}], "match_cd")

    rows = await repo.select("matches", filters={"match_cd": f"in.({TEST_MATCH_CD},nonexistent)"})

    assert len(rows) == 1
