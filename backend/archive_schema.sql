-- Schema for the archive Postgres instance running on ai-brain
-- (backend/docker-compose.yml service "sailfish-archive-postgres").
--
-- Holds athlete_readings/wind_readings older than the retention window once
-- they've been moved out of Supabase by app.archive.ArchiveManager. Plain
-- tables only - no RLS/auth/triggers, since this data is immutable history
-- read only by the backend's own /archive endpoints (see app/main.py).
--
-- Run once against a fresh database:
--   psql "$ARCHIVE_DATABASE_URL" -f archive_schema.sql

create table if not exists athlete_readings (
  id bigint primary key,
  race_cd text not null,
  team_cd text not null,
  team_name text,
  sail_no text,
  device_cd text,
  nationality text,
  captured_at_ms bigint not null,
  received_at_ms bigint,
  sog_knots double precision,
  cog_degree double precision,
  latitude double precision,
  longitude double precision,
  relative_signed_degree double precision,
  relative_angle_degree double precision,
  upwind_vmg_knots double precision,
  vmc_knots double precision,
  wind_reading_captured_at_ms bigint,
  phase text,
  created_at timestamptz
);

create index if not exists athlete_readings_race_team_time_idx
  on athlete_readings (race_cd, team_cd, captured_at_ms);

create table if not exists wind_readings (
  id bigint primary key,
  race_cd text not null,
  wind_instrument_cd text not null,
  wind_instrument_name text,
  device_cd text,
  roll_type text,
  captured_at_ms bigint not null,
  received_at_ms bigint,
  speed_knots double precision,
  direction_degree double precision,
  latitude double precision,
  longitude double precision,
  phase text,
  created_at timestamptz
);

create index if not exists wind_readings_race_time_idx
  on wind_readings (race_cd, captured_at_ms);

-- ---------------------------------------------------------------------------
-- Local-PostgreSQL-first telemetry pipeline (telemetry refactor).
--
-- The tables above (athlete_readings / wind_readings) were originally
-- write-once destinations for ArchiveManager moving *cold* rows out of
-- Supabase. They are reused as-is for that job. The tables below are new:
-- they are the *live* write path - LocalTelemetryWriter batch-inserts here
-- directly from the ingest queue, before/independently of Supabase, so
-- collection continues even if Supabase is fully unavailable.
--
-- raw_frames replaces Supabase's raw_messages as the primary destination for
-- unprocessed WebSocket/Hawkcast frames (see SUPABASE_RAW_MESSAGES_ENABLED
-- in app/config.py, default false: raw frames no longer go to Supabase at
-- all by default).
-- ---------------------------------------------------------------------------

create table if not exists raw_frames (
  id bigserial primary key,
  race_cd text not null,
  source text not null,           -- 'sailfish' | 'hawkcast'
  topic text,
  phase text,
  payload jsonb not null,
  received_at timestamptz not null default now()
);

-- Retention purge scans by received_at only; race_cd is used for occasional
-- debugging lookups, not for high-frequency queries, so a single composite
-- index covers both without doubling write-time index maintenance.
create index if not exists raw_frames_received_at_idx on raw_frames (received_at);
create index if not exists raw_frames_race_time_idx on raw_frames (race_cd, received_at);

-- Full-fidelity normalized telemetry (every packet, not just cold history).
-- Structurally the same shape as the archive athlete_readings table above,
-- but this one is written to continuously during a live race, so it gets an
-- identity PK (no dependency on a Supabase-assigned id) plus a source column
-- so Hawkcast and SailFish readings share one table (planned.md phase 10).
create table if not exists telemetry_athlete_readings (
  id bigserial primary key,
  race_cd text not null,
  team_cd text not null,
  team_name text,
  sail_no text,
  device_cd text,
  nationality text,
  source text not null default 'sailfish',   -- 'sailfish' | 'hawkcast'
  captured_at_ms bigint not null,
  received_at_ms bigint not null,
  sog_knots double precision,
  cog_degree double precision,
  latitude double precision,
  longitude double precision,
  relative_signed_degree double precision,
  relative_angle_degree double precision,
  upwind_vmg_knots double precision,
  vmc_knots double precision,
  wind_reading_captured_at_ms bigint,
  rank integer,
  phase text,
  created_at timestamptz not null default now(),
  unique (race_cd, team_cd, captured_at_ms, source)
);

-- The two indexes replay/history queries actually need: "give me team X's
-- track between t0 and t1" and "give me everyone's track for race Y in
-- order". Deliberately no per-column indexes on sog/cog/lat/lon etc - this
-- table is write-heavy and those columns are never filtered on directly.
create index if not exists telemetry_athlete_race_team_time_idx
  on telemetry_athlete_readings (race_cd, team_cd, captured_at_ms);
create index if not exists telemetry_athlete_race_time_idx
  on telemetry_athlete_readings (race_cd, captured_at_ms);

create table if not exists telemetry_wind_readings (
  id bigserial primary key,
  race_cd text not null,
  wind_instrument_cd text not null,
  wind_instrument_name text,
  device_cd text,
  roll_type text,
  source text not null default 'sailfish',
  captured_at_ms bigint not null,
  received_at_ms bigint not null,
  speed_knots double precision,
  direction_degree double precision,
  latitude double precision,
  longitude double precision,
  phase text,
  created_at timestamptz not null default now(),
  unique (race_cd, wind_instrument_cd, captured_at_ms, source)
);

create index if not exists telemetry_wind_race_time_idx
  on telemetry_wind_readings (race_cd, captured_at_ms);

-- Optional ranking snapshots (phase 3 asked for these as "optional" - kept
-- minimal, one row per race+team+captured_at rank change, not per-packet).
create table if not exists ranking_snapshots (
  id bigserial primary key,
  race_cd text not null,
  team_cd text not null,
  rank integer not null,
  captured_at_ms bigint not null,
  created_at timestamptz not null default now()
);

create index if not exists ranking_snapshots_race_time_idx
  on ranking_snapshots (race_cd, captured_at_ms);

-- Ingestion metadata: one row per (race_cd, source) tracking pipeline health,
-- used by the /health/status endpoint and by tests, independent of Supabase.
create table if not exists ingestion_metadata (
  race_cd text not null,
  source text not null,
  packets_received bigint not null default 0,
  packets_written bigint not null default 0,
  last_packet_at timestamptz,
  last_write_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (race_cd, source)
);

-- NOTE ON PARTITIONING: current expected volume (tens of boats, race
-- durations of hours, retention of weeks) does not justify native
-- partitioning yet - a plain btree index on (race_cd, captured_at_ms) is
-- sufficient and keeps the migration simple. If retention grows to months
-- or write volume grows an order of magnitude, convert
-- telemetry_athlete_readings/telemetry_wind_readings/raw_frames to
-- `partition by range (received_at)` (monthly) - the id/unique-constraint
-- shape above is compatible with that conversion without an app-level
-- rewrite, only a table migration.
