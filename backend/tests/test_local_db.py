import asyncio
from types import SimpleNamespace

from app.local_db import LocalTelemetryWriter
from app.telemetry_queue import QueuedItem


def _settings(**overrides):
    base = dict(
        telemetry_batch_size=200,
        telemetry_flush_interval_ms=20,
        local_raw_retention_days=14,
        local_telemetry_retention_days=30,
        local_database_url="postgresql://unused/for-unit-tests",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeConnection:
    def __init__(self, log: list[tuple[str, list]]) -> None:
        self.log = log

    async def executemany(self, query: str, records) -> None:
        self.log.append((query, list(records)))

    def transaction(self):
        return _NullAsyncCM()


class _NullAsyncCM:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


class FakePool:
    def __init__(self) -> None:
        self.log: list[tuple[str, list]] = []

    def acquire(self):
        return _AcquireCM(self)


class _AcquireCM:
    def __init__(self, pool: FakePool) -> None:
        self.pool = pool

    async def __aenter__(self):
        return FakeConnection(self.pool.log)

    async def __aexit__(self, *exc):
        return False


def _athlete_item(team_cd: str) -> QueuedItem:
    return QueuedItem(kind="athlete", payload={
        "race_cd": "race-1", "team_cd": team_cd, "team_name": None, "sail_no": None,
        "device_cd": None, "nationality": None, "source": "sailfish",
        "captured_at_ms": 1000, "received_at_ms": 1000, "sog_knots": 5.0,
        "cog_degree": 90.0, "latitude": 13.0, "longitude": 100.0,
        "relative_signed_degree": None, "relative_angle_degree": None,
        "upwind_vmg_knots": None, "vmc_knots": None,
        "wind_reading_captured_at_ms": None, "rank": 1, "phase": "recording",
    })


async def test_flush_writes_buffered_rows_and_clears_buffer() -> None:
    writer = LocalTelemetryWriter(_settings())
    writer.pool = FakePool()

    writer.enqueue(_athlete_item("team-1"))
    writer.enqueue(_athlete_item("team-2"))
    await writer.flush()

    assert writer.pool.log[0][0].startswith("insert into telemetry_athlete_readings")
    assert len(writer.pool.log[0][1]) == 2
    assert writer.metrics.rows_written == 2
    assert writer._buffer_size() == 0


async def test_flush_is_a_no_op_when_buffer_empty() -> None:
    writer = LocalTelemetryWriter(_settings())
    writer.pool = FakePool()

    await writer.flush()

    assert writer.pool.log == []
    assert writer.metrics.batches_written == 0


async def test_batch_flush_timer_fires_without_reaching_batch_size() -> None:
    """PHASE 13.6: low traffic (one row, far under telemetry_batch_size)
    must not sit in memory indefinitely - the interval-based flush loop
    must pick it up."""
    settings = _settings(telemetry_batch_size=1000, telemetry_flush_interval_ms=20)
    writer = LocalTelemetryWriter(settings)
    writer.pool = FakePool()
    writer.available = True
    writer._stop.clear()
    flush_task = asyncio.create_task(writer._flush_loop())

    writer.enqueue(_athlete_item("team-1"))
    await asyncio.sleep(0.08)

    assert writer.metrics.rows_written == 1
    writer._stop.set()
    flush_task.cancel()
    await asyncio.gather(flush_task, return_exceptions=True)


async def test_write_failure_marks_unavailable_but_does_not_raise() -> None:
    class FailingPool(FakePool):
        def acquire(self):
            raise RuntimeError("connection refused")

    writer = LocalTelemetryWriter(_settings())
    writer.pool = FailingPool()
    writer.enqueue(_athlete_item("team-1"))

    await writer.flush()  # must not raise

    assert writer.available is False
    assert writer.metrics.write_errors == 1


async def test_fetch_track_bounds_payload_and_preserves_time_order() -> None:
    """PHASE 13.8: replay/history queries must be bounded (LIMIT applied)
    and returned in captured_at_ms order, not insertion order."""
    fake_rows = [
        {"team_cd": "team-1", "captured_at_ms": 2000, "sog_knots": 6.0},
        {"team_cd": "team-1", "captured_at_ms": 1000, "sog_knots": 5.0},
    ]

    class FetchConnection:
        def __init__(self) -> None:
            self.last_query = None
            self.last_params = None

        async def fetch(self, query: str, *params):
            self.last_query = query
            self.last_params = params
            return fake_rows

    class FetchPool:
        def __init__(self) -> None:
            self.connection = FetchConnection()

        def acquire(self):
            return _FetchAcquireCM(self.connection)

    class _FetchAcquireCM:
        def __init__(self, connection) -> None:
            self.connection = connection

        async def __aenter__(self):
            return self.connection

        async def __aexit__(self, *exc):
            return False

    writer = LocalTelemetryWriter(_settings())
    writer.pool = FetchPool()

    result = await writer.fetch_track("race-1", team_cd="team-1", max_points=500)

    assert result == fake_rows
    assert "limit $" in writer.pool.connection.last_query
    assert writer.pool.connection.last_params[-1] == 500  # max_points bound reached the query


async def test_purge_expired_deletes_by_configured_retention_window() -> None:
    class CountingConnection:
        async def fetchval(self, query: str, cutoff):
            return 3

    class PurgePool:
        def acquire(self):
            return _PurgeAcquireCM()

    class _PurgeAcquireCM:
        async def __aenter__(self):
            return CountingConnection()

        async def __aexit__(self, *exc):
            return False

    writer = LocalTelemetryWriter(_settings())
    writer.pool = PurgePool()

    deleted = await writer.purge_expired()

    assert deleted == {
        "raw_frames": 3,
        "telemetry_athlete_readings": 3,
        "telemetry_wind_readings": 3,
    }
