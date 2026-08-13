"""Static structural checks on firebase/database.rules.json.

NOT an emulator-based rule simulation - no Firebase Local Emulator Suite is
available in this backend-only Python environment/session (would need
Node.js + firebase-tools installed and network access to fetch it, neither
confirmed safe/available here). These tests instead assert the rules JSON
itself has the shape the design requires: no blanket `auth != null` grants
race data to every user, all writes are Admin-SDK-only (`.write: false`
everywhere, since the Admin SDK bypasses rules entirely), and read access to
race data is scoped through racePermissions/role, not open to any
authenticated user. Real behavior should still be verified with
`firebase emulators:start --only database` before this ships to production.
"""

import json
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parent.parent.parent / "firebase" / "database.rules.json"


def _load_rules() -> dict:
    return json.loads(RULES_PATH.read_text())["rules"]


def test_rules_file_exists_and_parses() -> None:
    rules = _load_rules()
    assert "live" in rules
    assert "raceStatus" in rules


def test_top_level_read_write_denied_by_default() -> None:
    rules = _load_rules()
    assert rules[".read"] is False
    assert rules[".write"] is False


def test_no_client_write_access_anywhere() -> None:
    """PHASE 6: only the Admin SDK (which bypasses rules) may write - no
    node in the tree should grant client write access."""
    rules = _load_rules()

    def check(node, path=""):
        if isinstance(node, dict):
            if ".write" in node:
                assert node[".write"] is False, f"unexpected client write access at {path}"
            for key, value in node.items():
                if not key.startswith("."):
                    check(value, f"{path}/{key}")

    check(rules)


def test_live_race_read_is_scoped_not_blanket_auth() -> None:
    """PHASE 6: must not be the blanket `auth != null` pattern the brief
    explicitly warns against - must reference racePermissions or role."""
    live_read_rule = rules = _load_rules()["live"]["$raceId"][".read"]
    assert live_read_rule != "auth != null"
    assert "racePermissions" in live_read_rule
    assert "role" in live_read_rule


def test_race_status_read_uses_same_scoping_as_live() -> None:
    rules = _load_rules()
    assert rules["raceStatus"]["$raceId"][".read"] == rules["live"]["$raceId"][".read"]


def test_users_node_only_readable_by_self() -> None:
    rules = _load_rules()
    read_rule = rules["users"]["$uid"][".read"]
    assert "auth.uid === $uid" in read_rule
