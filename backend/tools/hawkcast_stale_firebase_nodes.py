"""Finds (and, only with --delete, removes) stale HawkCast Firebase RTDB
athlete nodes left over from the pre-2026-08-14 identity scheme
(hawkcast:{athleteId}, replaced by hawkcast:device:{deviceId} - see
app/hawkcast.py's _normalize()).

DRY-RUN BY DEFAULT. Never touches SailFish nodes (only inspects
/live/{race_cd}/athletes where race_cd starts with "hawkcast:") and never
touches /live root or anything outside that scope.

A node under a hawkcast: race is considered stale-and-safe-to-delete only
when ALL of the following hold:
  1. Its key does NOT start with "device:" (i.e. it's the old
     hawkcast:{athleteId} scheme, not the current hawkcast:device:{id}
     scheme) - proves it belongs to the old identity scheme.
  2. Its `updatedAt` is older than --stale-hours (default 6h) - proves
     it's not currently being updated (a live, actively-updating node,
     even under the old scheme in theory, is never touched).
  3. race_cd itself starts with "hawkcast:" - proves it's HawkCast-
     specific, never a SailFish race.

If a node's shape doesn't clearly match either scheme, or updatedAt is
missing/unparseable, it is reported as UNCERTAIN and never auto-deleted
even with --delete.

Usage:
    cd backend
    python tools/hawkcast_stale_firebase_nodes.py                # dry-run report only
    python tools/hawkcast_stale_firebase_nodes.py --delete        # actually delete stale nodes
    python tools/hawkcast_stale_firebase_nodes.py --stale-hours 12
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.firebase_init import init_firebase, shutdown_firebase  # noqa: E402


def classify_live_nodes(
    live_root: dict, *, now_ms: float, stale_cutoff_ms: float
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """Pure classification logic (extracted for testing) - returns
    (stale, kept, uncertain), each a list of (race_cd, team_cd[, reason])."""
    stale: list[tuple[str, str]] = []
    kept: list[tuple[str, str, str]] = []
    uncertain: list[tuple[str, str, str]] = []

    for race_cd, race_node in live_root.items():
        if not race_cd.startswith("hawkcast:"):
            continue  # never touch SailFish races
        athletes = (race_node or {}).get("athletes") or {}
        for team_cd, athlete in athletes.items():
            if team_cd.startswith("device:"):
                kept.append((race_cd, team_cd, "current scheme (hawkcast:device:*)"))
                continue
            updated_at = (athlete or {}).get("updatedAt")
            if not isinstance(updated_at, (int, float)):
                uncertain.append((race_cd, team_cd, "updatedAt missing/unparseable"))
                continue
            age_ms = now_ms - updated_at
            if age_ms < stale_cutoff_ms:
                kept.append((race_cd, team_cd, f"old scheme but recently updated ({age_ms / 3600000:.1f}h ago)"))
                continue
            stale.append((race_cd, team_cd))

    return stale, kept, uncertain


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delete", action="store_true", help="actually delete stale nodes (default: dry-run report only)")
    parser.add_argument("--stale-hours", type=float, default=6.0, help="minimum age (hours) before a node is eligible for cleanup")
    args = parser.parse_args()

    settings = Settings()
    state = init_firebase(settings)
    if not state.available:
        print(f"Firebase not available: {state.init_error}", file=sys.stderr)
        sys.exit(1)

    from firebase_admin import db as firebase_db

    live_root = firebase_db.reference("/live", app=state.app).get() or {}
    now_ms = time.time() * 1000
    stale_cutoff_ms = args.stale_hours * 3600 * 1000

    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=now_ms, stale_cutoff_ms=stale_cutoff_ms)

    print(f"=== HawkCast stale Firebase node scan ({'DELETE' if args.delete else 'DRY-RUN'}) ===\n")
    print(f"stale-hours threshold: {args.stale_hours}h\n")
    print(f"Stale (old-scheme, inactive >{args.stale_hours}h): {len(stale)}")
    for race_cd, team_cd in stale:
        print(f"  {race_cd}/athletes/{team_cd}")
    print(f"\nKept (current scheme or recently active): {len(kept)}")
    print(f"\nUncertain (never auto-deleted): {len(uncertain)}")
    for race_cd, team_cd, reason in uncertain:
        print(f"  {race_cd}/athletes/{team_cd} - {reason}")

    if args.delete and stale:
        print(f"\nDeleting {len(stale)} stale node(s)...")
        for race_cd, team_cd in stale:
            firebase_db.reference(f"/live/{race_cd}/athletes/{team_cd}", app=state.app).delete()
        print("Done.")
    elif stale:
        print(f"\n(dry-run: nothing deleted - re-run with --delete to remove these {len(stale)} node(s))")

    shutdown_firebase(state)


if __name__ == "__main__":
    main()
