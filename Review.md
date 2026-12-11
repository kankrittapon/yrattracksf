# Code Review — `main` @ `4c8ed10`

Reviewed: `4c8ed10` ("sweep stale Tailscale Funnel references to Cloudflare Tunnel"), the working tree (clean), plus the code that commit and its docs describe. This is a review document, not a change log — nothing below has been fixed yet.

## Summary

The ingress migration is documented correctly in `backend/docker-compose.yml` and the README Networking section, but the sweep left two current-tense Tailscale references behind, and one section of the README now tells readers a prerequisite (`Tailscale` + Supabase JWT) that is no longer true.

Separately, the dashboard is still hard-wired to Supabase for collector status, data-quality events, and a Realtime channel, while the backend has moved collector/quality state to local Postgres and treats Supabase as legacy/optional. That is the only finding here with a plausible runtime failure, and it is the main "hardcoded" item worth acting on.

---

## What we will fix

### P1 — Dashboard still hard-depends on Supabase (half-migrated)

**Where:** `frontend/src/components/race-dashboard.tsx:107, 145-146, 162-175`, `frontend/src/lib/supabase/client.ts`

`load()` constructs a browser Supabase client unconditionally and reads:

- `supabase.from("collector_status")` → the live collector card and the health panel
- `supabase.from("data_quality_events")` → the whole Quality section
- `supabase.channel("live:{race}")` on `collector_status` → the realtime refresh

Meanwhile `backend/app/main.py` already serves `/collectors` and `/collectors/{race_cd}` from the local repository, and the code comments right above these reads say collector/quality state is supposed to be local-first. `backend/app/config.py` treats Supabase as `supabase_legacy_archive_enabled = False` by default.

**Why it matters:** `createClient()` runs *before* the `try` block, and `setLoading(false)` is not in a `finally`. If `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_ANON_KEY` are ever unset (the documented end-state of the migration), the client constructor throws, `load()` rejects, and the dashboard sits on its loading state forever instead of showing an empty/offline panel. Even with env present, the read depends on Supabase being up and on anon RLS policies still allowing public `SELECT` on those two tables — both of which the backend migration was meant to remove.

**Fix:**
1. Replace the `collector_status` reads with `historyRequest('/collectors/{race_cd}')` (already authenticated, same shape family as `Collector`; normalize in one place).
2. Add a backend endpoint for the quality feed (`GET /diagnostics/{race_cd}/events` or fold recent events into `/diagnostics/{race_cd}`), then move the Quality section onto it. Today there is no backend source at all for `data_quality_events`, so this is the one piece of work that cannot just be a client swap.
3. Replace the Realtime subscription with either a short poll (the file already uses `useVisibleInterval` at 3–10 s) or a Firebase RTDB node, matching how `live_athlete_state` was migrated.
4. Once nothing imports `@/lib/supabase/*`, delete the two `@supabase/*` deps and the two env vars from `frontend/.env.example`, `frontend/README.md`, and `README.md:1068-1069`.
5. In the meantime (small, safe, do it regardless): wrap `load()` in `try/finally` with `setLoading(false)` so a failed client never produces an infinite spinner.

**Done when:** with `NEXT_PUBLIC_SUPABASE_*` absent, the dashboard still renders races, collector status, and quality events.

### P1 — `README.md:968-970` describes the wrong auth and the wrong network

> ทุก endpoint ยกเว้น `/health` ต้องส่ง Supabase Bearer JWT ของผู้ใช้ role `admin` และอุปกรณ์ต้องเชื่อม Tailscale

Both clauses are false against `main.py`: every gated route depends on `require_firebase_user` / `require_firebase_admin` / `require_race_access` (Firebase session cookie, no Supabase JWT), and the device no longer needs Tailscale to reach port 8000. The endpoint table under it is still accurate; only this paragraph is stale.

**Fix:** rewrite as Firebase session cookie + Cloudflare Tunnel (no device-side network membership), and note the public `/public/*` routes need no auth at all.

### P2 — `frontend/src/app/api/session/route.ts:8` still says "Tailscale Funnel domain"

The last current-tense Tailscale reference outside the intentionally-untouched Hawkcast/legacy areas, in a file that this commit's own description names as the cookie flow. Change to "Cloudflare Tunnel domain".

### P2 — `backend/app/security.py:24-25` asserts an unverified behavior

> Cloudflare Tunnel's default behavior does forward the real visitor IP (via `Cf-Connecting-Ip` / a proper `X-Forwarded-For` chain) … That hasn't been re-verified live…

Two problems:

- It states as fact the thing the next sentence retracts. Phrase as expectation ("is expected to forward …, unlike Funnel; not yet verified here").
- `Cf-Connecting-Ip` is not a mechanism uvicorn sees — with `--proxy-headers`, `request.client.host` is rewritten only from `X-Forwarded-For`. If this is ever switched to per-IP keying, the check is (a) that `cloudflared` emits/overwrites `X-Forwarded-For`, (b) `forwarded_allow_ips` is still loopback-only, and (c) nothing can reach `:8000` directly to spoof that header. Put that list in the docstring, since it is the real reason for the current global key.

### P2 — `frontend/src/components/race-dashboard.tsx:964` health row is always green

```tsx
<HealthRow label="การควบคุมผ่าน Cloudflare Tunnel" ok={true} value="ต้องยืนยันตัวตนแอดมิน"/>
```

`ok={true}` shows a success check to every viewer, including non-admins, next to text saying admin auth is required. Drive it from the session state (`role === "admin"` is already fetched into `role`), or render the row neutral when the viewer is not an admin.

### P3 — Test docstrings read as present tense

`backend/tests/test_rate_limit.py:1-5`, `backend/tests/test_public_rate_limit.py:4` narrate the Tailscale collapse as current. Add "at the time" / "under the then-current Tailscale ingress" so history is not mistaken for the live topology.

---

## Hardcode audit

No hardcoded IPs and no committed secrets were found in application code. `backend/.env` is untracked (`git ls-files` shows only the two `.env.example` files), and `hawkcast_bridge.py` reads `HAWKCAST_YRAT_URL` / `HAWKCAST_YRAT_TOKEN` from the environment.

| Location | Hardcoded value | Verdict | Action |
|---|---|---|---|
| `backend/app/config.py:23` | `sailfish_tenant_id = "139"` | **Fix.** Deployment-specific, and it is a *default*, so a misconfigured deploy silently talks to someone else's tenant. | Empty default + required-when-collector-enabled validation, documented in `.env.example`. |
| `frontend/src/components/race-dashboard.tsx:145-146,163,172` | Table names `collector_status`, `data_quality_events`, channel `live:{race}` | **Fix.** This is the P1 item above — not literal string hardcoding so much as a hardcoded *data source*. | Move to backend endpoints. |
| `frontend/src/lib/supabase/client.ts:5-6` | `process.env.X!` non-null assertions | **Fix.** Turns a missing config into a constructor throw at render time. | Removed when Supabase dep goes; otherwise validate and fail visibly. |
| `frontend/src/app/api/session/route.ts:14` | `yrattracksf.vercel.app` in a comment | **Low.** Deployment name baked into source. | Say "the frontend origin". |
| `frontend/.env.example:9-14` | Firebase project id / sender id / app id for `tracker-e732d` | **Keep, with a note.** These are public config by design, but a fork inherits this project's IDs and will silently send auth traffic to it. | One comment line: replace these four when deploying your own project. |
| `frontend/src/components/race-dashboard.tsx` (multiple) | Poll intervals `3000`, `5000`, `10000`; `max_points=1200/5000/10000`; abort timeout `6000` | **Low / keep.** Per-view tuning, not deployment config. | Optionally hoist to named constants at the top of the file. |
| `external/hawkcast-extension/*.js` | `https://hawkcast.n-sportstracking-lab.com/...`, `hawkcast3d...` | **Keep.** Third-party site URLs; not ours to parameterize. | — |
| `backend/app/security.py` `_global_key` | One shared anonymous rate-limit bucket | **Keep (deliberate).** | Covered by the P2 doc note, not a code change. |
| `hawkcast-bridge-v2.1/hawkcast_bridge.py` | Bind host/port via CLI, URLs/token via env | **Good.** Nothing to do. | — |

The only hardcode that can actually cause a production incident is `sailfish_tenant_id` (wrong-tenant default) and the Supabase coupling (dashboard stall). Everything else is cosmetic or intentional.

---

## Out of scope / not changed

- Hawkcast's Tailscale/LAN isolation and its `README.md` section — intentionally separate, verified as still correct.
- Historical explanations of the Funnel IP-collapse finding in `security.py` — keep as context, just fix the tense/claim as above.
- The `README.md` Supabase migrations section and legacy `supabase/` tree — still referenced by the legacy archive path; removal is a separate decision.

## Verification

No checks were run for this review: `4c8ed10` changes only docstrings, comments, and UI copy. The P1 dashboard fix will need `npm run build` (or `tsc --noEmit`) plus a manual load with `NEXT_PUBLIC_SUPABASE_*` unset; the backend quality endpoint will need a pytest case alongside the existing `tests/test_public.py` / `tests/test_main.py` coverage.
