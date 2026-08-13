-- Local-PostgreSQL-first telemetry refactor: SailFish/Hawkcast readings no
-- longer INSERT into public.athlete_readings / public.wind_readings (that
-- write path now goes to local Postgres; see backend/app/telemetry_pipeline.py
-- and backend/app/live_sync.py). Those two tables, and the triggers that
-- populated live_athlete_state/live_wind_state from them, are now fed only
-- by ArchiveManager's cold-archive backfill, which never runs a fresh
-- INSERT with a new id - so reading_id, a NOT NULL foreign key into those
-- tables, can no longer be satisfied by the application's live-state upsert.
--
-- Without this migration, backend/app/live_sync.py's upsert into
-- live_athlete_state/live_wind_state fails with a not-null/foreign-key
-- violation on every attempt, once Supabase is reachable again - this was
-- not caught earlier because Supabase was unavailable for the entire
-- session that introduced live_sync.py, so the upsert was only ever
-- exercised against a fake repository in tests, never the real schema.

-- Drop any foreign key on reading_id by name lookup rather than a fixed
-- guessed constraint name, since the exact auto-generated name isn't
-- confirmed (Supabase has been unreachable this session to check directly).
do $$
declare
  fk record;
begin
  for fk in
    select tc.constraint_name, tc.table_name
    from information_schema.table_constraints tc
    join information_schema.key_column_usage kcu
      on tc.constraint_name = kcu.constraint_name
     and tc.table_schema = kcu.table_schema
    where tc.constraint_type = 'FOREIGN KEY'
      and tc.table_schema = 'public'
      and tc.table_name in ('live_athlete_state', 'live_wind_state')
      and kcu.column_name = 'reading_id'
  loop
    execute format('alter table public.%I drop constraint %I', fk.table_name, fk.constraint_name);
  end loop;
end $$;

alter table public.live_athlete_state alter column reading_id drop not null;
alter table public.live_wind_state alter column reading_id drop not null;

comment on column public.live_athlete_state.reading_id is
  'Legacy reference to public.athlete_readings.id from the pre-refactor write path. '
  'No longer populated by the local-PostgreSQL-first pipeline (kept nullable for backward compatibility, not dropped).';
comment on column public.live_wind_state.reading_id is
  'Legacy reference to public.wind_readings.id from the pre-refactor write path. '
  'No longer populated by the local-PostgreSQL-first pipeline (kept nullable for backward compatibility, not dropped).';

-- The athlete_reading_updates_live / wind_reading_updates_live triggers
-- (from 202607280001_initial_schema.sql) are left in place - they are now
-- effectively dead code (they only fire on INSERT/UPDATE to
-- athlete_readings/wind_readings, which nothing does anymore under the new
-- pipeline), but removing them is out of scope for this fix and not
-- required for correctness.
