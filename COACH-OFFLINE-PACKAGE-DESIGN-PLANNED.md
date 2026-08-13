# Coach Offline Race Package — Design Groundwork (PLANNED, NOT IMPLEMENTED)

**Status: planning document only.** No backend exporter, no auth model, no
frontend import code exists yet. Nothing in this file should be treated as
current behavior. See `planned.md` and `README.md` ("แผนในอนาคต") for the
one-paragraph summary this document expands on.

## Why

Local PostgreSQL is now the full-fidelity telemetry store
(`telemetry_athlete_readings`, `telemetry_wind_readings`, see
`backend/archive_schema.sql`). Supabase intentionally does not hold
per-packet history anymore. A coach who wants to review a finished race in
detail should not need either direct Supabase access or a way to pull
unbounded rows through a live API — they should download one race, once,
as a self-contained file.

## Package format: `race-package.yrat`

A `.yrat` file is a zip archive (versioned, checksummed) containing:

```
race-package.yrat
├── manifest.json          # format version, checksum, generated_at, race_cd, scope
├── race.json              # race metadata: match, class, round, start/end, status
├── teams.json              # team_cd, sail_no, name, nationality, device_cd
├── ranking.json             # final ranking snapshot(s), if available
├── telemetry.jsonl.gz       # compressed athlete + wind readings, one race only
└── course.json (optional)   # marks/course geometry, if the source has it
```

### `manifest.json` (sketch, not final)

```json
{
  "format_version": "1",
  "race_cd": "...",
  "generated_at": "2026-08-13T00:00:00Z",
  "generated_by": "coach-export/<coach principal id>",
  "checksum_sha256": "<sha256 of the archive contents, computed before zipping>",
  "row_counts": {"athlete_readings": 0, "wind_readings": 0}
}
```

The checksum lets the importer (browser) verify the package wasn't
truncated or corrupted before writing it into IndexedDB/OPFS.

## Backend exporter API (design only)

Proposed shape, matching the existing `/api/races/{race_cd}/*` family:

```
GET /api/races/{race_cd}/export-package
```

- Reads only from local PostgreSQL (`telemetry_athlete_readings`,
  `telemetry_wind_readings`, plus race/team metadata already synced from
  Supabase into local tables or re-fetched at export time) — **never** a
  raw SQL dump, never a Supabase service-role credential handed to the
  client.
- Scoped to exactly one `race_cd` per request — no "export everything"
  endpoint.
- Streams/builds the zip server-side, returns it as a normal HTTP response;
  the coach's browser never talks to Postgres or Supabase directly.

## Scoped coach credential model (design only)

- A coach is **not** a Supabase `admin` — a new, narrower role/claim is
  needed (e.g. `role: coach` with an explicit `authorized_race_cds` claim
  or a lookup table), separate from the existing `admin`/`viewer` roles in
  `backend/app/security.py`.
- `require_admin`-style dependency would become `require_coach_for_race(race_cd)`,
  checking the JWT's claims (or a Supabase table) against the requested
  `race_cd` before the export endpoint does any work — reject before
  touching local Postgres if the coach isn't authorized for that race.
- No Supabase `SUPABASE_SERVICE_ROLE_KEY` or any other backend secret is
  ever exposed to the coach's browser at any point in this flow.

## Frontend import (design only, out of scope for backend work)

- Package downloaded once, verified by `checksum_sha256`, then unzipped
  and written into IndexedDB/OPFS in the browser for offline replay.
- No backend/Supabase round-trip needed after import — this is explicitly
  why the local-first telemetry refactor matters here: without it, a
  per-race export would have had to page through Supabase `raw_messages`,
  which is exactly the pattern that caused the original incident.

## Explicitly out of scope for this document

- Any actual backend route, database migration, or frontend code
- The coach auth/role model in Supabase (schema, RLS policies)
- Compression/format tuning, package size limits
- Multi-race bundles (v1 is single-race only, by design, to bound export size)

## Before implementing

This needs its own design review — in particular the coach auth/claims
model touches `backend/app/security.py` and Supabase RLS, which are
security-sensitive and deserve scrutiny independent of this session's
telemetry-pipeline validation work.
