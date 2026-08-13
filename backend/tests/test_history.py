import inspect
from types import SimpleNamespace

from app.history import ATHLETE_READING_COLUMNS, WIND_READING_COLUMNS, HistoryImportManager, _columns_only


def test_history_nearest_wind_and_freshness_window() -> None:
    manager = HistoryImportManager(
        SimpleNamespace(wind_freshness_seconds=5),
        SimpleNamespace(),
        SimpleNamespace(),
    )
    wind = [
        {"captured_at_ms": 1_000, "direction_degree": 0},
        {"captured_at_ms": 8_000, "direction_degree": 90},
    ]
    athletes = [
        {"captured_at_ms": 4_000, "sog_knots": 4, "cog_degree": 0},
        {"captured_at_ms": 20_000, "sog_knots": 4, "cog_degree": 0},
    ]

    manager._calculate_wind_metrics(athletes, wind)

    assert athletes[0]["relative_angle_degree"] == 0
    assert athletes[0]["upwind_vmg_knots"] == 4
    assert "relative_angle_degree" not in athletes[1]


def test_history_deduplicates_by_race_team_and_timestamp() -> None:
    rows = [
        {"race_cd": "r", "team_cd": "a", "captured_at_ms": 1, "sog_knots": 1},
        {"race_cd": "r", "team_cd": "a", "captured_at_ms": 1, "sog_knots": 2},
    ]
    result = HistoryImportManager._deduplicate(
        rows, ("race_cd", "team_cd", "captured_at_ms")
    )
    assert len(result) == 1
    assert result[0]["sog_knots"] == 2


def test_columns_only_strips_raw_runtime_from_wind_row() -> None:
    """Regression for the production 429->history-import bug: decoder
    output includes raw_runtime, which has no matching column on the
    archive wind_readings table (see app/history.py's WIND_READING_COLUMNS
    docstring) - _columns_only must drop it before persistence."""
    row = {
        "race_cd": "r1", "wind_instrument_cd": "w1", "speed_knots": 5.0,
        "captured_at_ms": 1000, "raw_runtime": [1, 2, 3], "phase": "recording",
    }
    filtered = _columns_only(row, WIND_READING_COLUMNS)
    assert "raw_runtime" not in filtered
    assert filtered["speed_knots"] == 5.0


def test_columns_only_strips_raw_runtime_from_athlete_row() -> None:
    row = {
        "race_cd": "r1", "team_cd": "t1", "sog_knots": 5.0,
        "captured_at_ms": 1000, "raw_runtime": [1, 2, 3], "phase": "recording",
    }
    filtered = _columns_only(row, ATHLETE_READING_COLUMNS)
    assert "raw_runtime" not in filtered
    assert filtered["sog_knots"] == 5.0


def test_columns_only_never_invents_keys_not_present_in_row() -> None:
    """Missing optional fields (e.g. a row with no wind_reading_captured_at_ms
    yet) must stay absent rather than become an explicit None - upsert's
    dynamic column-set is derived per-batch from whichever keys exist."""
    filtered = _columns_only({"race_cd": "r1"}, ATHLETE_READING_COLUMNS)
    assert filtered == {"race_cd": "r1"}


def test_import_guarded_success_sets_archived_at() -> None:
    """Regression: the frontend (race-dashboard.tsx exportCsv/replay) and
    the public archive visibility check (_public_archived_race in
    app/main.py) both branch on races.archived_at, not history_imported_at,
    to know a race's data now lives in the cold archive tables. Without
    setting it, a successfully-imported race's Replay/CSV/wind-trend stay
    silently empty because the frontend keeps querying the live-telemetry
    /track endpoint instead of /archive/*-history."""
    source = inspect.getsource(inspect.getmodule(HistoryImportManager))
    success_block = source.split('"status": "completed"')[1].split("except asyncio.CancelledError")[0]
    assert '"archived_at"' in success_block


def test_history_import_manager_has_no_collector_dependency() -> None:
    """Historical import must work independently of live WebSocket/token
    availability - HistoryImportManager must never import or reference
    the collector/live-token machinery, so a finished-race import can
    never accidentally arm a Live collector."""
    source = inspect.getsource(inspect.getmodule(HistoryImportManager))
    for forbidden in ("CollectorManager", "RaceCollector", "LiveTokenProvider", ".arm(", "collectors."):
        assert forbidden not in source, f"app/history.py unexpectedly references {forbidden!r}"
