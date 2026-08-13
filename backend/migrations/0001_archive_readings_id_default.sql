-- Additive migration: give athlete_readings.id / wind_readings.id a
-- sequence-backed DEFAULT so HistoryImportManager (app/history.py) can
-- insert brand-new rows without inventing an id itself.
--
-- Context: these two tables were originally write-once destinations for
-- ArchiveManager (app/archive.py) moving cold rows out of Supabase, always
-- carrying over the row's original Supabase-assigned id explicitly - hence
-- no DEFAULT was ever needed. The new historical-import path
-- (HistoryImportManager._import_race) writes genuinely new rows with no
-- Supabase-origin id, so it needs one. This does not change ArchiveManager's
-- behavior: an explicit id in an INSERT always overrides a column DEFAULT
-- in Postgres, so its existing explicit-id inserts are unaffected.
--
-- Purely additive: no column dropped, no data touched, no table locked
-- beyond the brief ALTER TABLE metadata change. Safe to re-run (IF NOT
-- EXISTS / idempotent CREATE SEQUENCE + unconditional but harmless
-- setval/ALTER).
--
-- Run once against the archive Postgres:
--   psql "$ARCHIVE_DATABASE_URL" -f migrations/0001_archive_readings_id_default.sql

create sequence if not exists athlete_readings_id_seq owned by athlete_readings.id;
select setval('athlete_readings_id_seq', coalesce((select max(id) from athlete_readings), 0) + 1, false);
alter table athlete_readings alter column id set default nextval('athlete_readings_id_seq');

create sequence if not exists wind_readings_id_seq owned by wind_readings.id;
select setval('wind_readings_id_seq', coalesce((select max(id) from wind_readings), 0) + 1, false);
alter table wind_readings alter column id set default nextval('wind_readings_id_seq');

-- HistoryImportManager upserts on (race_cd, team_cd, captured_at_ms) /
-- (race_cd, wind_instrument_cd, captured_at_ms) so a retried import is
-- idempotent instead of duplicating rows - same convention as
-- telemetry_athlete_readings/telemetry_wind_readings's unique constraints.
-- These tables never had one (ArchiveManager only ever INSERTs, it never
-- upserts), so ON CONFLICT has nothing to match without this. Tables are
-- currently empty of history-import-origin rows so this is safe to add
-- directly; if pre-existing archived rows ever collided on this key it
-- would mean genuine duplicate data already present, which this command
-- would surface as an error rather than silently accepting.
create unique index if not exists athlete_readings_race_team_captured_uq
  on athlete_readings (race_cd, team_cd, captured_at_ms);
create unique index if not exists wind_readings_race_instrument_captured_uq
  on wind_readings (race_cd, wind_instrument_cd, captured_at_ms);
