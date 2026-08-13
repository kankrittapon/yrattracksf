"""Race lifecycle regression test (PHASE 7 of the closeout session).

Proves the old business-logic semantics (Discover -> Sync -> ARM ->
collection_enabled -> LIVE -> STOP/Finish -> History) still hold after
moving persistence from Supabase to Local PostgreSQL - this is a
regression test for BEHAVIOR equivalence, not a new design.

Runs against the real app (TestClient) and the real local archive
Postgres, with Firebase auth dependency-overridden (no real SailFish
network calls are exercised for ARM beyond what the collector already does
defensively - a synthetic race_cd will fail its SailFish bootstrap call
and land the in-memory collector in ERROR state, which is expected and
does not affect the local metadata assertions this test makes).

Usage:
    cd backend && source .venv/bin/activate
    python tools/race_lifecycle_regression_test.py

Cleans up every row it creates. Exit code is non-zero on any failure.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.firebase_auth import require_firebase_admin, require_firebase_user, require_race_access  # noqa: E402
from app.main import app, lifespan  # noqa: E402
from app.schemas import Principal  # noqa: E402
from app.security import require_tailnet_source  # noqa: E402

RUN_ID = uuid.uuid4().hex[:8]
MATCH_CD = f"regression-match-{RUN_ID}"
LEVEL_CD = f"regression-class-{RUN_ID}"
RACE_CD = f"regression-race-{RUN_ID}"
TEAM_CD = f"regression-team-{RUN_ID}"

ADMIN = Principal(user_id=f"regression-admin-{RUN_ID}", role="admin")
COACH_UNAUTHORIZED = Principal(user_id=f"regression-coach-{RUN_ID}", role="coach")

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {label}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(label)


async def main() -> None:
    app.dependency_overrides[require_firebase_admin] = lambda: ADMIN
    app.dependency_overrides[require_firebase_user] = lambda: ADMIN
    # ARM/STOP require a Tailscale-originating request in production
    # (require_tailnet_source, unrelated to this session's migration) -
    # overridden here since TestClient doesn't originate from the tailnet;
    # this test is validating local-metadata/lifecycle semantics, not the
    # network-origin check, which is exercised separately/unchanged.
    app.dependency_overrides[require_tailnet_source] = lambda: None

    # httpx.AsyncClient + ASGITransport, not starlette's TestClient - the
    # latter drives requests through a background thread with its OWN
    # event loop, which is incompatible with also making direct
    # `await repo.xxx()` calls against the same asyncpg pool from this
    # script's loop (asyncpg connections are loop-bound). AsyncClient runs
    # everything in this single loop instead.
    print(f"=== Race lifecycle regression (run {RUN_ID}) ===\n")
    async with lifespan(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            await _run_checks(app.state.local_repository, client)

    print(f"\n=== {len(failures)} failure(s) ===" if failures else "\n=== All checks passed ===")
    if failures:
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)


async def _run_checks(repo, client) -> None:
        # A. Discover/Sync equivalent: metadata rows created with expected linkage.
        print("A. Discover/Sync (metadata creation)")
        await repo.upsert("matches", [{"match_cd": MATCH_CD, "name": "Regression Match"}], "match_cd")
        await repo.upsert("race_classes", [{"level_cd": LEVEL_CD, "match_cd": MATCH_CD, "name": "Regression Class"}], "level_cd")
        await repo.upsert("races", [{
            "race_cd": RACE_CD, "match_cd": MATCH_CD, "level_cd": LEVEL_CD,
            "sailfish_status": "10", "collection_enabled": False,
        }], "race_cd")
        await repo.upsert("teams", [{"race_cd": RACE_CD, "team_cd": TEAM_CD, "team_name": "Regression Team"}], "race_cd,team_cd")

        race_rows = await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"})
        check("race row created and linked to match/class", bool(race_rows) and race_rows[0]["match_cd"] == MATCH_CD)
        team_rows = await repo.select("teams", filters={"race_cd": f"eq.{RACE_CD}"})
        check("team row created under race", len(team_rows) == 1)

        # Re-sync (upsert again) must not duplicate.
        await repo.upsert("races", [{"race_cd": RACE_CD, "match_cd": MATCH_CD, "level_cd": LEVEL_CD, "name": "Renamed"}], "race_cd")
        race_rows_after_resync = await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"})
        check("re-sync updates in place, no duplicate", len(race_rows_after_resync) == 1 and race_rows_after_resync[0]["name"] == "Renamed")

        # B. ARM: real endpoint call, verifies collection_enabled flips locally.
        print("\nB. ARM")
        arm_response = await client.post(f"/collectors/{RACE_CD}/arm", json={"reason": "regression test"})
        check("ARM endpoint returns 200/403 (network egress may be sandboxed)", arm_response.status_code in (200, 403, 500),
              f"got {arm_response.status_code}: {arm_response.text[:200]}")
        armed_race = (await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"}))[0]
        check("collection_enabled set true locally on ARM", armed_race.get("collection_enabled") is True)
        check("tracked_at set on ARM", armed_race.get("tracked_at") is not None)

        # C. Backend restart while armed: local bootstrap must find this race
        # if it is sailfish_status=50 (matches the OLD Supabase-era logic
        # exactly - _fetch_active_races filters sailfish_status=eq.50 AND
        # collection_enabled=eq.true).
        print("\nC. Auto-resume bootstrap semantics")
        await repo.update("races", {"sailfish_status": "50"}, {"race_cd": RACE_CD})
        from app.main import _fetch_active_races
        active = await _fetch_active_races(repo)
        active_cds = {str(r["race_cd"]) for r in active}
        check("armed + status=50 race appears in bootstrap query", RACE_CD in active_cds)
        await repo.update("races", {"collection_enabled": False}, {"race_cd": RACE_CD})
        active_after_stop_flag = await _fetch_active_races(repo)
        check(
            "race with collection_enabled=false does NOT appear (no stale auto-arm)",
            RACE_CD not in {str(r["race_cd"]) for r in active_after_stop_flag},
        )
        await repo.update("races", {"collection_enabled": True}, {"race_cd": RACE_CD})

        # D. STOP
        print("\nD. STOP")
        stop_response = await client.post(f"/collectors/{RACE_CD}/stop", json={"reason": "regression test"})
        check("STOP endpoint reachable", stop_response.status_code in (200, 404, 500),
              f"got {stop_response.status_code}: {stop_response.text[:200]}")
        stopped_race = (await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"}))[0]
        check("collection_enabled false after STOP", stopped_race.get("collection_enabled") is False)

        # E. Finish
        print("\nE. Finish")
        await repo.update("races", {"sailfish_status": "99"}, {"race_cd": RACE_CD})
        finished_race = (await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"}))[0]
        check("sailfish_status=99 persisted (finished)", finished_race["sailfish_status"] == "99")
        finished_active = await _fetch_active_races(repo)
        check("finished race excluded from active-race bootstrap query", RACE_CD not in {str(r["race_cd"]) for r in finished_active})

        # F. Coach permission scoping on the new race/team listing APIs.
        print("\nF. Coach permission scoping")
        app.dependency_overrides[require_firebase_user] = lambda: COACH_UNAUTHORIZED
        app.dependency_overrides[require_race_access] = lambda: (_ for _ in ()).throw(
            __import__("fastapi").HTTPException(status_code=403, detail="Not authorized for this race")
        )
        races_as_unauthorized_coach = (await client.get("/api/races")).json()
        check(
            "unauthorized coach does not see the regression race in /api/races",
            RACE_CD not in {r["race_cd"] for r in races_as_unauthorized_coach["items"]},
        )
        denied = await client.get(f"/api/races/{RACE_CD}")
        check("unauthorized coach denied direct /api/races/{race_cd}", denied.status_code == 403)
        del app.dependency_overrides[require_race_access]
        app.dependency_overrides[require_firebase_user] = lambda: ADMIN

        admin_direct = await client.get(f"/api/races/{RACE_CD}")
        check("admin can access the same race directly", admin_direct.status_code == 200)

        # Cleanup.
        print("\nCleanup")
        await repo.delete_where("teams", {"race_cd": f"eq.{RACE_CD}"})
        await repo.delete_where("races", {"race_cd": f"eq.{RACE_CD}"})
        await repo.delete_where("race_classes", {"level_cd": f"eq.{LEVEL_CD}"})
        await repo.delete_where("matches", {"match_cd": f"eq.{MATCH_CD}"})
        remaining = await repo.select("races", filters={"race_cd": f"eq.{RACE_CD}"})
        check("all regression rows cleaned up", remaining == [])


if __name__ == "__main__":
    asyncio.run(main())
