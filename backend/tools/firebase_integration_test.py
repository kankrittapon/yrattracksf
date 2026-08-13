"""Real Firebase integration test (PHASE 24) - NOT part of the default
pytest suite, since it needs real Firebase Admin SDK credentials and
network access to the real project. Run manually:

    cd backend
    FIREBASE_CREDENTIALS_PATH=/path/to/service-account.json \\
        python tools/firebase_integration_test.py

Or rely on FIREBASE_CREDENTIALS_PATH / GOOGLE_APPLICATION_CREDENTIALS
already set in the environment (e.g. inside the running container, or via
backend/.env). Does not hardcode or print any credential path contents,
project IDs, or tokens beyond what's already in Settings/.env.

Exercises (against the real RTDB, then cleans up every node it touched):
  - role assignment (/users/{uid}/role)
  - race permission grant / check / list / revoke (/racePermissions/{uid}/{raceId})
  - live-state coalescing publish via FirebaseLivePublisher (multi-location update)

Does NOT exercise RTDB security *rules* directly (that requires a client
SDK call with a real ID token subject to the rules, not the Admin SDK,
which bypasses rules by design) - the rules themselves were already
verified against a real Firebase Auth user before this session (see
README.md "Security Rules"); this script re-verifies the Admin-SDK-side
plumbing that the rules are written to trust after that authorization
step already succeeded.

Exit code is non-zero if any assertion fails, so this can be wired into
CI/manual pre-deploy checks later.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.firebase_auth import (  # noqa: E402
    _check_race_permission_sync,
    _get_role_sync,
    _grant_race_permission_sync,
    _list_race_permissions_sync,
    _revoke_race_permission_sync,
    _set_role_sync,
)
from app.firebase_init import init_firebase, shutdown_firebase  # noqa: E402
from app.firebase_live import FirebaseLivePublisher  # noqa: E402

# Namespaced with a random suffix and a "pytest-integration" prefix so a
# concurrent run, or a leftover from a crashed prior run, can never collide
# with real data and is trivially identifiable for manual cleanup if this
# script is ever killed mid-run.
RUN_ID = uuid.uuid4().hex[:8]
TEST_UID = f"integration-test-{RUN_ID}"
TEST_RACE = f"integration-test-race-{RUN_ID}"


async def test_role_and_permissions(state) -> None:
    await asyncio.to_thread(_set_role_sync, state.app, TEST_UID, "coach")
    role = await asyncio.to_thread(_get_role_sync, state.app, TEST_UID)
    assert role == "coach", f"expected role 'coach', got {role!r}"

    await asyncio.to_thread(_grant_race_permission_sync, state.app, TEST_UID, TEST_RACE)
    granted = await asyncio.to_thread(_check_race_permission_sync, state.app, TEST_UID, TEST_RACE)
    assert granted is True, "expected race permission to be granted"

    listed = await asyncio.to_thread(_list_race_permissions_sync, state.app, TEST_UID)
    assert listed.get(TEST_RACE) is True, f"expected {TEST_RACE} in permission list, got {listed}"

    await asyncio.to_thread(_revoke_race_permission_sync, state.app, TEST_UID, TEST_RACE)
    still_granted = await asyncio.to_thread(_check_race_permission_sync, state.app, TEST_UID, TEST_RACE)
    assert still_granted is False, "expected race permission to be revoked"

    print("  [PASS] role assignment + race permission grant/check/list/revoke")


async def test_live_publisher(settings: Settings, state) -> None:
    publisher = FirebaseLivePublisher(settings, state)
    publisher.update({
        "race_cd": TEST_RACE, "team_cd": "team-integration-1",
        "latitude": 13.0, "longitude": 100.0, "sog_knots": 5.0,
        "cog_degree": 90.0, "captured_at_ms": 1_700_000_000_000, "source": "sailfish",
    })
    await publisher._publish_once()

    from firebase_admin import db as firebase_db
    node = await asyncio.to_thread(
        lambda: firebase_db.reference(f"/live/{TEST_RACE}/athletes/team-integration-1", app=state.app).get()
    )
    assert node is not None, "expected live-state node to exist after publish"
    assert node.get("capturedAtMs") == 1_700_000_000_000

    print("  [PASS] FirebaseLivePublisher writes real RTDB live-state nodes")


async def cleanup(state) -> None:
    from firebase_admin import db as firebase_db
    await asyncio.to_thread(lambda: firebase_db.reference(f"/users/{TEST_UID}", app=state.app).delete())
    await asyncio.to_thread(lambda: firebase_db.reference(f"/racePermissions/{TEST_UID}", app=state.app).delete())
    await asyncio.to_thread(lambda: firebase_db.reference(f"/live/{TEST_RACE}", app=state.app).delete())
    await asyncio.to_thread(lambda: firebase_db.reference(f"/raceStatus/{TEST_RACE}", app=state.app).delete())
    print(f"  [OK] cleaned up all test nodes for run {RUN_ID}")


async def main() -> None:
    settings = Settings()
    state = init_firebase(settings)
    if not state.available:
        print(f"SKIPPED: Firebase not configured/reachable ({state.init_error})")
        sys.exit(0)

    print(f"Running Firebase integration tests (run id: {RUN_ID})...")
    try:
        await test_role_and_permissions(state)
        await test_live_publisher(settings, state)
    except AssertionError as exc:
        print(f"  [FAIL] {exc}")
        await cleanup(state)
        shutdown_firebase(state)
        sys.exit(1)
    else:
        await cleanup(state)
        shutdown_firebase(state)
        print("All Firebase integration tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
