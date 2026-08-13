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

-- id has no DEFAULT here deliberately: ArchiveManager (app/archive.py) always
-- supplies an explicit id carried over from the row's original Supabase id
-- when migrating cold history out of Supabase. HistoryImportManager
-- (app/history.py) writes brand-new rows with no such upstream id, so an
-- additive sequence-backed default is added below (migrations/
-- 0001_archive_readings_id_default.sql) purely so those inserts don't need
-- to invent ids themselves; explicit ids from ArchiveManager still simply
-- override the default as normal Postgres insert behavior.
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

-- See migrations/0001_archive_readings_id_default.sql for the full
-- rationale - baked in here too so a fresh database created straight from
-- this file doesn't need that migration replayed separately.
create sequence if not exists athlete_readings_id_seq owned by athlete_readings.id;
alter table athlete_readings alter column id set default nextval('athlete_readings_id_seq');
create sequence if not exists wind_readings_id_seq owned by wind_readings.id;
alter table wind_readings alter column id set default nextval('wind_readings_id_seq');

-- Lets HistoryImportManager's upsert-on-retry be idempotent (ON CONFLICT
-- needs a matching unique constraint) - see migrations/
-- 0001_archive_readings_id_default.sql for the full rationale.
create unique index if not exists athlete_readings_race_team_captured_uq
  on athlete_readings (race_cd, team_cd, captured_at_ms);
create unique index if not exists wind_readings_race_instrument_captured_uq
  on wind_readings (race_cd, wind_instrument_cd, captured_at_ms);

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

-- ---------------------------------------------------------------------------
-- Local metadata / control-plane (Supabase critical-dependency removal).
--
-- Ownership of races/teams/matches/devices/collector-control-state and
-- history-import job state moves here from Supabase - app/local_metadata.py
-- (LocalRepository) is the only thing that reads/writes these tables.
-- Mirrors the Supabase schema's columns closely (same field names) so
-- app/collector.py, app/hawkcast.py, app/tracker.py, and app/history.py
-- needed only their repository dependency swapped, not their row shapes
-- rewritten. Supabase's own copies of these tables remain untouched and
-- are now LEGACY/OPTIONAL (see README.md "Supabase Dependency Audit").
-- ---------------------------------------------------------------------------

create table if not exists matches (
  match_cd text primary key,
  name text,
  starts_at timestamptz,
  ends_at timestamptz,
  country text,
  city text,
  is_public boolean not null default false,
  synced_at timestamptz,
  raw_metadata jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists race_classes (
  level_cd text primary key,
  match_cd text not null references matches(match_cd) on delete cascade,
  name text,
  logo_url text,
  public_live_enabled boolean not null default false,
  public_history_enabled boolean not null default false,
  raw_metadata jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
create index if not exists race_classes_match_idx on race_classes (match_cd);

create table if not exists races (
  race_cd text primary key,
  match_cd text references matches(match_cd) on delete cascade,
  level_cd text references race_classes(level_cd) on delete set null,
  name text,
  rounds text,
  group_name text,
  sailfish_status text,
  start_at timestamptz,
  end_at timestamptz,
  main_wind_instrument_cd text,
  collection_enabled boolean not null default false,
  tracked_at timestamptz,
  archived_at timestamptz,
  history_imported_at timestamptz,
  raw_metadata jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
create index if not exists races_match_idx on races (match_cd);
create index if not exists races_status_idx on races (sailfish_status, collection_enabled);

create table if not exists teams (
  race_cd text not null references races(race_cd) on delete cascade,
  team_cd text not null,
  team_name text,
  sail_no text,
  nationality text,
  team_area text,
  device_cd text,
  race_team_color text,
  raw_metadata jsonb not null default '{}'::jsonb,
  primary key (race_cd, team_cd)
);

create table if not exists devices (
  race_cd text not null references races(race_cd) on delete cascade,
  device_cd text not null,
  device_type text not null,
  first_seen_at timestamptz,
  last_seen_at timestamptz,
  raw_metadata jsonb not null default '{}'::jsonb,
  primary key (race_cd, device_cd, device_type)
);

create table if not exists wind_instruments (
  race_cd text not null references races(race_cd) on delete cascade,
  wind_instrument_cd text not null,
  name text,
  device_cd text,
  roll_type text,
  is_main boolean not null default false,
  raw_metadata jsonb not null default '{}'::jsonb,
  primary key (race_cd, wind_instrument_cd)
);

create table if not exists collector_status (
  race_cd text primary key references races(race_cd) on delete cascade,
  state text not null,
  websocket_connected boolean not null default false,
  sailfish_status text,
  phase_source text,
  last_message_at timestamptz,
  last_error text,
  messages_received integer not null default 0,
  normalized_readings integer not null default 0,
  reconnects integer not null default 0,
  token_source text,
  token_expires_at timestamptz,
  last_token_refresh_at timestamptz,
  websocket_last_connected_at timestamptz,
  websocket_last_disconnected_at timestamptz,
  websocket_last_error text,
  websocket_last_error_at timestamptz,
  transport_mode text,
  last_status_poll_error text,
  last_status_poll_error_at timestamptz,
  updated_at timestamptz not null default now()
);

create table if not exists race_events (
  id bigserial primary key,
  race_cd text not null references races(race_cd) on delete cascade,
  event_type text not null,
  captured_at timestamptz not null,
  phase text,
  payload jsonb not null default '{}'::jsonb,
  unique (race_cd, event_type)
);

create table if not exists data_quality_events (
  id bigserial primary key,
  race_cd text references races(race_cd) on delete cascade,
  event_type text not null,
  severity text not null,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists data_quality_events_race_idx on data_quality_events (race_cd, created_at desc);

create table if not exists audit_logs (
  id bigserial primary key,
  actor_id text,
  action text not null,
  race_cd text,
  reason text,
  created_at timestamptz not null default now()
);
create index if not exists audit_logs_race_idx on audit_logs (race_cd, created_at desc);

create table if not exists history_imports (
  race_cd text primary key references races(race_cd) on delete cascade,
  status text not null default 'pending',
  scheduled_for timestamptz,
  started_at timestamptz,
  completed_at timestamptz,
  progress_percent numeric,
  attempts integer not null default 0,
  last_error text,
  athlete_readings_count integer,
  wind_readings_count integer,
  updated_at timestamptz not null default now()
);
create index if not exists history_imports_due_idx on history_imports (status, scheduled_for);

create table if not exists tracker_device_state (
  race_cd text not null references races(race_cd) on delete cascade,
  team_cd text not null,
  team_name text,
  sail_no text,
  captured_at_ms bigint,
  signal_status text,
  checked_at timestamptz not null default now(),
  primary key (race_cd, team_cd)
);

create table if not exists race_tracker_status (
  race_cd text primary key references races(race_cd) on delete cascade,
  track_open boolean not null default false,
  total_gps integer not null default 0,
  online_gps integer not null default 0,
  stale_gps integer not null default 0,
  offline_gps integer not null default 0,
  last_signal_at_ms bigint,
  checked_at timestamptz not null default now()
);
