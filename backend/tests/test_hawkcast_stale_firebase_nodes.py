import importlib.util
import pathlib

_spec = importlib.util.spec_from_file_location(
    "hawkcast_stale_firebase_nodes",
    pathlib.Path(__file__).resolve().parent.parent / "tools" / "hawkcast_stale_firebase_nodes.py",
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
classify_live_nodes = _module.classify_live_nodes

NOW_MS = 1_800_000_000_000.0
SIX_HOURS_MS = 6 * 3600 * 1000


def test_current_scheme_node_always_kept() -> None:
    live_root = {
        "hawkcast:2951": {"athletes": {"device:101071062": {"updatedAt": 0}}},
    }
    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=NOW_MS, stale_cutoff_ms=SIX_HOURS_MS)
    assert stale == []
    assert kept == [("hawkcast:2951", "device:101071062", "current scheme (hawkcast:device:*)")]


def test_old_scheme_node_inactive_past_threshold_is_stale() -> None:
    live_root = {
        "hawkcast:2951": {"athletes": {"hawkcast:15139": {"updatedAt": NOW_MS - SIX_HOURS_MS - 1}}},
    }
    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=NOW_MS, stale_cutoff_ms=SIX_HOURS_MS)
    assert stale == [("hawkcast:2951", "hawkcast:15139")]


def test_old_scheme_node_recently_updated_is_kept_not_stale() -> None:
    """Even under the old identity scheme, an actively-updating node must
    never be deleted."""
    live_root = {
        "hawkcast:2951": {"athletes": {"hawkcast:15139": {"updatedAt": NOW_MS - 1000}}},
    }
    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=NOW_MS, stale_cutoff_ms=SIX_HOURS_MS)
    assert stale == []
    assert len(kept) == 1


def test_missing_updated_at_is_uncertain_never_auto_deleted() -> None:
    live_root = {
        "hawkcast:2951": {"athletes": {"hawkcast:15139": {}}},
    }
    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=NOW_MS, stale_cutoff_ms=SIX_HOURS_MS)
    assert stale == []
    assert len(uncertain) == 1


def test_sailfish_races_never_scanned_at_all() -> None:
    """A SailFish race, even with a device:-less key that looks similar to
    an old HawkCast identity, must never be touched - only race_cd
    prefixed hawkcast: is ever considered."""
    live_root = {
        "some-sailfish-race-cd": {"athletes": {"sf-team-1": {"updatedAt": 0}}},
    }
    stale, kept, uncertain = classify_live_nodes(live_root, now_ms=NOW_MS, stale_cutoff_ms=SIX_HOURS_MS)
    assert stale == []
    assert kept == []
    assert uncertain == []
