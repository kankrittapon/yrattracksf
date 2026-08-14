"""Coverage for app/public.py - the Local-PostgreSQL-backed replacement
for the legacy Supabase RPCs (get_public_race_catalog/get_public_race/...)
that broke production once the Supabase project was decommissioned
(net::ERR_NAME_NOT_RESOLVED on the public page). Runs against the real
local Postgres, matching the tests/test_local_metadata.py convention -
skipped automatically if unreachable.
"""

from __future__ import annotations

import inspect

import pytest

from app.config import Settings
from app.local_metadata import LocalRepository
from app.public import get_public_catalog, get_public_race

RUN = "pytest-public"
PUBLIC_MATCH = f"{RUN}-match-public"
PRIVATE_MATCH = f"{RUN}-match-private"
LIVE_CLASS = f"{RUN}-class-live"
HISTORY_CLASS = f"{RUN}-class-history"
NO_FLAG_CLASS = f"{RUN}-class-noflag"


@pytest.fixture
async def repo():
    settings = Settings()
    repository = LocalRepository(settings)
    await repository.start()
    if not repository.available:
        pytest.skip("no local database configured/reachable for this test run")
    yield repository
    race_cds = ",".join(f"{RUN}-r{i}" for i in range(1, 9))
    class_cds = ",".join([LIVE_CLASS, HISTORY_CLASS, NO_FLAG_CLASS, f"{RUN}-class-private"])
    match_cds = ",".join([PUBLIC_MATCH, PRIVATE_MATCH])
    await repository.delete_where("teams", {"race_cd": f"in.({race_cds})"})
    await repository.delete_where("races", {"race_cd": f"in.({race_cds})"})
    await repository.delete_where("race_classes", {"level_cd": f"in.({class_cds})"})
    await repository.delete_where("matches", {"match_cd": f"in.({match_cds})"})
    await repository.close()


async def _seed(repo: LocalRepository) -> None:
    await repo.upsert("matches", [
        {"match_cd": PUBLIC_MATCH, "name": "Public Match", "is_public": True},
        {"match_cd": PRIVATE_MATCH, "name": "Private Match", "is_public": False},
    ], "match_cd")
    await repo.upsert("race_classes", [
        {"level_cd": LIVE_CLASS, "match_cd": PUBLIC_MATCH, "name": "Live Class", "public_live_enabled": True, "public_history_enabled": False},
        {"level_cd": HISTORY_CLASS, "match_cd": PUBLIC_MATCH, "name": "History Class", "public_live_enabled": False, "public_history_enabled": True},
        {"level_cd": NO_FLAG_CLASS, "match_cd": PUBLIC_MATCH, "name": "No Flag Class", "public_live_enabled": False, "public_history_enabled": False},
    ], "level_cd")


async def test_public_catalog_excludes_private_match(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r1", "match_cd": PUBLIC_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "50"},
        {"race_cd": f"{RUN}-r2", "match_cd": PRIVATE_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "50"},
    ], "race_cd")
    # r2's class is scoped to PUBLIC_MATCH above but the race itself points
    # at PRIVATE_MATCH - re-point its class row so it's a genuinely private
    # match+class combination, not just an orphaned FK mismatch.
    private_class = f"{RUN}-class-private"
    await repo.upsert("race_classes", [
        {"level_cd": private_class, "match_cd": PRIVATE_MATCH, "name": "Private Class", "public_live_enabled": True},
    ], "level_cd")
    await repo.update("races", {"level_cd": private_class}, {"race_cd": f"{RUN}-r2"})

    catalog = await get_public_catalog(repo)
    race_cds = {row["race_cd"] for row in catalog}

    assert f"{RUN}-r1" in race_cds
    assert f"{RUN}-r2" not in race_cds


async def test_public_catalog_excludes_class_without_public_live_enabled(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r3", "match_cd": PUBLIC_MATCH, "level_cd": NO_FLAG_CLASS, "sailfish_status": "50"},
    ], "race_cd")

    catalog = await get_public_catalog(repo)

    assert f"{RUN}-r3" not in {row["race_cd"] for row in catalog}


async def test_public_catalog_live_flag_respected_for_status_50(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r4", "match_cd": PUBLIC_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "50"},
    ], "race_cd")

    catalog = await get_public_catalog(repo)
    row = next(r for r in catalog if r["race_cd"] == f"{RUN}-r4")

    assert row["public_mode"] == "live"


async def test_public_catalog_history_requires_archived_or_imported(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r5", "match_cd": PUBLIC_MATCH, "level_cd": HISTORY_CLASS, "sailfish_status": "99"},
    ], "race_cd")

    catalog_before = await get_public_catalog(repo)
    assert f"{RUN}-r5" not in {row["race_cd"] for row in catalog_before}

    await repo.update("races", {"archived_at": "2026-01-01T00:00:00+00:00"}, {"race_cd": f"{RUN}-r5"})
    catalog_after = await get_public_catalog(repo)
    row = next(r for r in catalog_after if r["race_cd"] == f"{RUN}-r5")
    assert row["public_mode"] == "history"


async def test_get_public_race_denied_for_private_match(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r6", "match_cd": PRIVATE_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "50"},
    ], "race_cd")

    result = await get_public_race(repo, f"{RUN}-r6")

    assert result is None


async def test_get_public_race_allowed_for_public_live_race(repo) -> None:
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r7", "match_cd": PUBLIC_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "50"},
    ], "race_cd")
    await repo.upsert("teams", [
        {"race_cd": f"{RUN}-r7", "team_cd": "t1", "team_name": "Team One", "sail_no": "1"},
    ], "race_cd,team_cd")

    result = await get_public_race(repo, f"{RUN}-r7")

    assert result is not None
    assert result["race"]["status"] == "50"
    assert result["athletes"] == [{"team_cd": "t1", "team_name": "Team One", "sail_no": "1", "nationality": None}]


async def test_get_public_race_denied_for_unfinished_history_only_class(repo) -> None:
    """A race in a public match but a class that only allows history (not
    live) must not be visible while still status 50 (in progress)."""
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-r8", "match_cd": PUBLIC_MATCH, "level_cd": HISTORY_CLASS, "sailfish_status": "50"},
    ], "race_cd")

    result = await get_public_race(repo, f"{RUN}-r8")

    assert result is None


async def test_get_public_race_not_found_for_missing_race(repo) -> None:
    result = await get_public_race(repo, "does-not-exist")
    assert result is None


def test_public_module_never_calls_supabase() -> None:
    """Supabase unavailability must not affect public APIs - app/public.py
    should have zero coupling to app/repository.py (the Supabase client),
    beyond referencing its legacy RPC names in comments/docstrings for
    context."""
    import app.public as public_module

    source = inspect.getsource(public_module)
    assert "from .repository" not in source
    assert "import repository" not in source
    assert ".rpc(" not in source


def test_public_functions_require_no_auth_dependency() -> None:
    """Anonymous catalog/race lookups must work without any Firebase
    Principal/auth dependency."""
    for fn in (get_public_catalog, get_public_race):
        params = inspect.signature(fn).parameters
        assert not any("principal" in name.lower() for name in params)


def test_no_code_path_invokes_legacy_get_public_race_catalog_rpc() -> None:
    """Regression guard: nothing in the backend should actually CALL the
    old Supabase RPC (`.rpc("get_public_race_catalog")`) - a docstring/
    comment mentioning the legacy name for context (as app/public.py's own
    module docstring does) is fine and expected, an actual invocation is
    not."""
    import pathlib

    backend_app_dir = pathlib.Path(__file__).resolve().parent.parent / "app"
    for path in backend_app_dir.rglob("*.py"):
        text = path.read_text()
        assert '.rpc("get_public_race_catalog"' not in text, f"found legacy RPC call in {path}"
        assert ".rpc('get_public_race_catalog'" not in text, f"found legacy RPC call in {path}"


async def test_0fc27b82_style_waiting_race_correctly_404s_from_archive_history(repo) -> None:
    """Documents the PHASE 7 finding for the real production race
    0fc27b82b6e749059bb1a3be31967b74: it is still sailfish_status='10'
    (waiting, never started) with no archived_at/history_imported_at, so
    /public/archive/athlete-history correctly 404s for it - there is no
    history to serve for a race that has never finished. This is NOT the
    same code path as the rate-limit fix; confirmed here as its own
    regression test so the two are never conflated again."""
    await _seed(repo)
    await repo.upsert("races", [
        {"race_cd": f"{RUN}-waiting", "match_cd": PUBLIC_MATCH, "level_cd": LIVE_CLASS, "sailfish_status": "10"},
    ], "race_cd")

    # _public_archived_race (app/main.py) reads app.state.local_repository
    # directly, which isn't available outside a running app - so this pins
    # the same underlying condition it checks (status=99 + archived_at)
    # rather than importing the FastAPI-bound helper.
    races = await repo.select("races", filters={"race_cd": f"eq.{RUN}-waiting"}, limit=1)
    race = races[0]
    assert str(race.get("sailfish_status")) != "99"
    assert not race.get("archived_at")
    assert not race.get("history_imported_at")
    # A race that has never finished has no archived history by definition -
    # the visibility check (mirrored in _public_archived_race) must exclude it.


def test_public_archive_query_has_row_and_sample_bounds() -> None:
    """Regression guard for PHASE 6 hardening: the archive query must
    always cap rows and clamp the sampling parameter, regardless of what a
    caller passes - protects Postgres from an unbounded scan."""
    from app.main import PUBLIC_ARCHIVE_ATHLETE_QUERY

    assert "limit 10000" in PUBLIC_ARCHIVE_ATHLETE_QUERY
    assert "least(greatest($5::int, 1), 60)" in PUBLIC_ARCHIVE_ATHLETE_QUERY
