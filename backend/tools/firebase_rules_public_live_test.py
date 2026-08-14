"""Real Firebase RTDB security-rules test for the public-live read gate
added in firebase/database.rules.json (/publicRaces/{raceId}).

Unlike tools/firebase_integration_test.py (Admin SDK only, which always
bypasses rules by design), this exercises the RULES themselves - it needs
the Firebase Local Emulator Suite (database + auth), since the real
Database REST API only lets you skip rule enforcement with a legacy
database secret this project doesn't use, and there is no other way to
get a rules-enforced anonymous/authenticated read outside the client SDKs
or the emulator.

Run manually (requires Node/npx and network access to fetch firebase-tools
once):

    cd backend
    npx --yes firebase-tools@latest emulators:start --only database,auth \\
        --project demo-yrat --config ../firebase/firebase.json &
    sleep 8
    python tools/firebase_rules_public_live_test.py
    kill %1

Exit code is non-zero if any assertion fails.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DB_HOST = "127.0.0.1:9000"
AUTH_HOST = "127.0.0.1:9099"
NS = "demo-yrat-default-rtdb"
PROJECT = "demo-yrat"

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"  [{status}] {label}")
    if not condition:
        failures.append(label)


def _rest(method: str, path: str, params: str = "", body: bytes | None = None) -> tuple[int, bytes]:
    url = f"http://{DB_HOST}/{path}.json?ns={NS}{('&' + params) if params else ''}"
    req = urllib.request.Request(url, data=body, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _sign_up(email: str, password: str) -> tuple[str, str]:
    url = f"http://{AUTH_HOST}/identitytoolkit.googleapis.com/v1/accounts:signUp?key=fake-api-key"
    body = json.dumps({"email": email, "password": password, "returnSecureToken": True}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read())
    return data["localId"], data["idToken"]


def main() -> None:
    import firebase_admin
    from firebase_admin import credentials, db

    import os
    os.environ["FIREBASE_DATABASE_EMULATOR_HOST"] = DB_HOST

    app = firebase_admin.initialize_app(
        credentials.ApplicationDefault(),
        {"databaseURL": f"http://{DB_HOST}/?ns={NS}", "projectId": PROJECT},
        name="rules-test-seed",
    )

    coach_uid, coach_token = _sign_up("rules-test-coach@example.com", "password123")
    db.reference(f"/users/{coach_uid}", app=app).set({"role": "coach"})
    db.reference(f"/racePermissions/{coach_uid}", app=app).set({"private-race-1": True})

    athlete = {
        "lat": 1, "lon": 2, "speed": 3, "heading": 4, "rank": 1,
        "deviceId": "d1", "source": "sailfish", "capturedAtMs": 1000, "updatedAt": 1000,
    }
    db.reference("/publicRaces/public-race-1", app=app).set(True)
    db.reference("/live/public-race-1", app=app).set({"athletes": {"t1": athlete}})
    db.reference("/live/private-race-1", app=app).set({"athletes": {"t1": athlete}})

    print("=== Firebase RTDB public-live rule test (real emulator) ===\n")

    status, _ = _rest("GET", "live/public-race-1")
    check("anonymous read of PUBLIC race -> ALLOW", status == 200)

    status, _ = _rest("GET", "live/private-race-1")
    check("anonymous read of PRIVATE race -> DENY", status != 200)

    status, _ = _rest("GET", "live/private-race-1", params=f"auth={coach_token}")
    check("coach (racePermissions granted) read of PRIVATE race -> ALLOW", status == 200)

    status, _ = _rest("PUT", "live/public-race-1/athletes/hacker", body=b'{"lat":99}')
    check("anonymous WRITE to PUBLIC race -> DENY", status != 200)

    status, _ = _rest("PUT", "live/private-race-1/athletes/hacker", params=f"auth={coach_token}", body=b'{"lat":99}')
    check("coach WRITE to PRIVATE race -> DENY (writes are Admin-SDK-only)", status != 200)

    status, _ = _rest("GET", "live/some-other-nonflagged-race")
    check("anonymous read of arbitrary non-flagged race -> DENY", status != 200)

    print(f"\n=== {len(failures)} failure(s) ===" if failures else "\n=== All checks passed ===")
    if failures:
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
