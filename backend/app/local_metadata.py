"""Local-PostgreSQL metadata/control-plane repository (PHASE 3/4).

Replaces Supabase as the critical-path store for races/teams/matches/
devices/collector-status/history-import job state. Deliberately mirrors
`Repository`'s method signatures (select/upsert/update/update_where/
delete_where/insert/store_race_event_once/audit/upsert_batches) so
collector.py/tracker.py/history.py/main.py can be pointed at this instead
with minimal call-site changes - same PostgREST-style filter strings
(`"eq.value"`, `"in.(a,b)"`, `"lt.value"`, `"lte.value"`, `"gt.value"`,
`"is.null"`, `"not.is.null"`), parsed into parameterized SQL here instead
of forwarded to Supabase's REST API.

Uses its own asyncpg pool, separate from LocalTelemetryWriter's (PHASE 27) -
metadata queries (typically small, occasional) must never contend with or
block high-frequency telemetry batch writes.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

import asyncpg

from .config import Settings

logger = logging.getLogger(__name__)


_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def _coerce_filter_value(raw: str) -> tuple[Any, str]:
    """PostgREST filter values are always strings, but asyncpg's binary
    protocol is strict about matching the target column's Postgres type -
    passing the Python str "true" for a `boolean` column raises a
    DataError, and passing a string for a `timestamptz` column does too
    even with an explicit SQL-side `::timestamptz` cast (asyncpg's codec
    still requires a native datetime once it knows the parameter type is
    timestamptz - it does not itself parse ISO text). Returns (value,
    sql_cast_suffix); the cast suffix is unused now but kept in the
    signature in case a future column type needs one."""
    lowered = raw.lower()
    if lowered in ("true", "false"):
        return lowered == "true", ""
    if _ISO_DATETIME_RE.match(raw):
        try:
            return datetime.fromisoformat(raw), ""
        except ValueError:
            return raw, ""
    return raw, ""


def _parse_filter(column: str, expr: str, params: list[Any]) -> str:
    """Parses one PostgREST-style filter expression into a SQL fragment,
    appending its bind value(s) to `params` (1-indexed positional - the
    caller renumbers via len(params) after each append)."""
    if expr == "is.null":
        return f"{column} is null"
    if expr == "not.is.null":
        return f"{column} is not null"
    if expr.startswith("in.("):
        values = expr[len("in.("):-1].split(",") if expr[len("in.("):-1] else []
        placeholders = []
        for value in values:
            coerced, cast = _coerce_filter_value(value)
            params.append(coerced)
            placeholders.append(f"${len(params)}{cast}")
        return f"{column} in ({', '.join(placeholders) or 'null'})"
    for prefix, op in (("eq.", "="), ("neq.", "!="), ("lte.", "<="), ("gte.", ">="), ("lt.", "<"), ("gt.", ">")):
        if expr.startswith(prefix):
            coerced, cast = _coerce_filter_value(expr[len(prefix):])
            params.append(coerced)
            return f"{column} {op} ${len(params)}{cast}"
    raise ValueError(f"Unsupported filter expression: {expr!r}")


def _build_where(filters: dict[str, str] | None, params: list[Any]) -> str:
    if not filters:
        return ""
    clauses = [_parse_filter(column, expr, params) for column, expr in filters.items()]
    return " where " + " and ".join(clauses)


class LocalRepository:
    """Local-Postgres equivalent of app.repository.Repository, for
    metadata/control-plane state rather than telemetry."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.enabled = bool(settings.local_database_url)
        self.pool: asyncpg.Pool | None = None
        self.available = False

    async def start(self) -> None:
        if not self.enabled:
            logger.warning("LOCAL_DATABASE_URL is not set - local metadata repository disabled")
            return
        try:
            self.pool = await asyncpg.create_pool(self.settings.local_database_url, min_size=1, max_size=6)
            self.available = True
        except Exception:
            logger.exception("Failed to connect local metadata Postgres pool")
            self.available = False

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    async def select(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: dict[str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if not self.pool:
            return []
        params: list[Any] = []
        where = _build_where(filters, params)
        order_sql = f" order by {order.replace('.', ' ')}" if order else ""
        limit_sql = ""
        if limit:
            params.append(limit)
            limit_sql = f" limit ${len(params)}"
        query = f"select {columns} from {table}{where}{order_sql}{limit_sql}"
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(query, *params)
        return [dict(row) for row in rows]

    async def upsert(self, table: str, rows: list[dict[str, Any]], on_conflict: str) -> None:
        if not self.pool or not rows:
            return
        columns = sorted({key for row in rows for key in row})
        conflict_cols = on_conflict.split(",")
        update_cols = [c for c in columns if c not in conflict_cols]
        placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
        if update_cols:
            set_clause = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
            conflict_action = f"do update set {set_clause}"
        else:
            # Every column is part of the conflict key - nothing to update,
            # just make a repeat insert of an identical row a no-op instead
            # of a syntax error (`do update set <key> = excluded.<key>`
            # would be valid but pointless; `do nothing` is clearer).
            conflict_action = "do nothing"
        query = (
            f"insert into {table} ({', '.join(columns)}) values ({placeholders}) "
            f"on conflict ({on_conflict}) {conflict_action}"
        )
        records = [tuple(_encode(row.get(col)) for col in columns) for row in rows]
        async with self.pool.acquire() as connection:
            await connection.executemany(query, records)

    async def upsert_batches(self, table: str, rows: list[dict[str, Any]], on_conflict: str) -> None:
        batch_size = self.settings.batch_size or 500
        for offset in range(0, len(rows), batch_size):
            await self.upsert(table, rows[offset:offset + batch_size], on_conflict)

    async def insert(self, table: str, rows: list[dict[str, Any]]) -> None:
        if not self.pool or not rows:
            return
        columns = sorted({key for row in rows for key in row})
        placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
        query = f"insert into {table} ({', '.join(columns)}) values ({placeholders})"
        records = [tuple(_encode(row.get(col)) for col in columns) for row in rows]
        async with self.pool.acquire() as connection:
            await connection.executemany(query, records)

    async def update(self, table: str, values: dict[str, Any], filters: dict[str, str]) -> None:
        """Matches Repository.update()'s convention: `filters` values are
        raw (always eq-wrapped), not PostgREST operator strings."""
        if not self.pool or not values:
            return
        params: list[Any] = []
        set_cols = sorted(values)
        set_clause = ", ".join(f"{c} = ${i + 1}" for i, c in enumerate(set_cols))
        params.extend(_encode(values[c]) for c in set_cols)
        where_clauses = []
        for column, value in filters.items():
            params.append(value)
            where_clauses.append(f"{column} = ${len(params)}")
        query = f"update {table} set {set_clause} where {' and '.join(where_clauses)}"
        async with self.pool.acquire() as connection:
            await connection.execute(query, *params)

    async def update_where(self, table: str, values: dict[str, Any], params: dict[str, str]) -> None:
        """Matches Repository.update_where(): `params` are raw PostgREST
        filter expressions, e.g. {"id": "in.(1,2,3)"}."""
        if not self.pool or not values:
            return
        bind: list[Any] = []
        set_cols = sorted(values)
        set_clause = ", ".join(f"{c} = ${i + 1}" for i, c in enumerate(set_cols))
        bind.extend(_encode(values[c]) for c in set_cols)
        where = _build_where(params, bind)
        query = f"update {table} set {set_clause}{where}"
        async with self.pool.acquire() as connection:
            await connection.execute(query, *bind)

    async def delete_where(self, table: str, params: dict[str, str]) -> None:
        if not self.pool:
            return
        bind: list[Any] = []
        where = _build_where(params, bind)
        query = f"delete from {table}{where}"
        async with self.pool.acquire() as connection:
            await connection.execute(query, *bind)

    async def store_race_event_once(
        self, race_cd: str, event_type: str, captured_at: datetime, phase: str, payload: dict[str, Any],
    ) -> bool:
        if not self.pool:
            return False
        async with self.pool.acquire() as connection:
            inserted = await connection.fetchval(
                """
                insert into race_events (race_cd, event_type, captured_at, phase, payload)
                values ($1, $2, $3, $4, $5::jsonb)
                on conflict (race_cd, event_type) do nothing
                returning 1
                """,
                race_cd, event_type, captured_at, phase, _encode(payload),
            )
        return inserted is not None

    async def store_raw(
        self, race_cd: str, topic: str | None, phase: str, payload: Any, received_at: datetime,
    ) -> None:
        """Used by history.py for replay-chunk raw storage - lands in the
        same raw_frames table the live pipeline uses (archive_schema.sql),
        tagged source='sailfish' since history import is SailFish-only."""
        await self.insert("raw_frames", [{
            "race_cd": race_cd,
            "source": "sailfish",
            "topic": topic,
            "phase": phase,
            "payload": payload,
            "received_at": received_at,
        }])

    async def audit(self, user_id: str, action: str, race_cd: str | None, reason: str | None) -> None:
        await self.insert("audit_logs", [{
            "actor_id": user_id,
            "action": action,
            "race_cd": race_cd,
            "reason": reason,
            "created_at": datetime.now(UTC),
        }])


def _encode(value: Any) -> Any:
    """asyncpg wants dict/list values passed as JSON text for jsonb columns
    - callers pass plain dicts (matching Repository's PostgREST-JSON
    convention), so encode here rather than pushing this onto every caller.
    Also converts ISO datetime strings to real datetime objects - callers
    (history.py, collector.py, ...) format timestamps with `.isoformat()`
    to match Repository's REST/JSON convention, but asyncpg's binary
    protocol rejects a plain string for a timestamptz column."""
    if isinstance(value, (dict, list)):
        import json
        return json.dumps(value)
    if isinstance(value, str) and _ISO_DATETIME_RE.match(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return value
    return value
