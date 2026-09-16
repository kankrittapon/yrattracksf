# YRAT Track SF — SailFish Race Intelligence

ระบบเก็บ แสดง และเล่นย้อนหลังข้อมูลการแข่งขันเรือใบจาก SailFish และ Hawkcast
Repository นี้มีระบบหลัก 3 ส่วน ได้แก่ Frontend, Backend (FastAPI + Local PostgreSQL) และ Supabase

**สถานะเอกสารนี้:** ปรับปรุงให้ตรงกับสถาปัตยกรรม Local-PostgreSQL-first ของ telemetry
pipeline (SailFish + Hawkcast ผ่าน pipeline เดียวกัน, Local PostgreSQL เป็นแหล่งเก็บ
ประวัติหลัก, Supabase เก็บเฉพาะ live state/metadata) เอกสารด้านล่างอธิบายเฉพาะสิ่งที่มีอยู่
จริงในโค้ด ไม่ใช่แผนงานที่ยังไม่ได้ทำ (แผนที่ยังไม่ทำจะระบุว่า **PLANNED** ชัดเจน)

## ภาพรวมระบบ

```text
                               อ่านข้อมูลสด/ย้อนหลัง (live/metadata เท่านั้น)
ผู้ชมและสมาชิก ───────────────→ Vercel Frontend ───────────────→ Supabase
                                      │                            ↑
                                      │ คำสั่ง Admin (Firebase       │ live state + metadata
                                      │ admin auth ต่อ request)      │ (ไม่ใช่ telemetry เต็มรูปแบบ)
                                      ↓                            │
                            Cloudflare Tunnel HTTPS                │
                                      ↓                            │
                              ai-brain FastAPI (container: sailfish_collector) ─┘
                                      │        │
                     SailFish REST/WS │        │ POST /internal/hawkcast/ingest
                                      │        │
                                      ▼        ▼
                              Common Telemetry Pipeline (bounded queue)
                                      │                    │
                                      ▼                    ▼
                          Local PostgreSQL          Live-State Aggregator
                    (ai-brain, sailfish_archive_     (coalesces, publishes
                     postgres:5433) - full raw/       newest state only,
                     normalized history, source        every LIVE_SYNC_
                     of truth for replay                INTERVAL_MS)
                                                              │
                                                              ▼
                                                          Supabase
```

- Frontend อ่านข้อมูลจาก Supabase โดยตรง (live state ปัจจุบัน + metadata เท่านั้น ไม่ใช่ telemetry
  แบบละเอียดทุก packet อีกต่อไป)
- คำสั่งควบคุมถูกส่งจาก Browser ของ Admin ไป `ai-brain` ผ่าน Cloudflare Tunnel (เดิมผ่าน
  Tailscale Serve - ย้ายมา Cloudflare Tunnel แล้ว ดูหัวข้อ "Cloudflare Tunnel (production
  proxy path)" ด้านล่าง) — ความเป็นส่วนตัวตอนนี้มาจาก Firebase admin auth ที่เช็คทุก request
  ควบคุม ไม่ใช่จากการจำกัดเครือข่ายแบบ tailnet-only เหมือนเดิมอีกต่อไป
- Vercel Server ไม่ได้เชื่อมเข้า private network และไม่ได้เรียก Backend แทน Browser และไม่มีการ
  deploy/รัน Frontend บน `ai-brain` เลย — production Frontend อยู่บน Vercel เท่านั้น
- Backend ติดต่อ SailFish และ Supabase แบบขาออก และไม่เปิด listening port ให้เข้าถึงตรงๆ จาก
  อินเทอร์เน็ต (uvicorn bind `127.0.0.1` เท่านั้น) — Cloudflare Tunnel เป็นการเชื่อมต่อขาออกจาก
  `ai-brain` ไปหา Cloudflare เหมือนเดิม แต่ผลคือตอนนี้ backend เข้าถึงได้จากอินเทอร์เน็ตสาธารณะ
  ผ่าน hostname ที่ตั้งไว้ (ต่างจาก Tailscale Serve เดิมที่จำกัดแค่ tailnet)
- Container ชื่อ `sailfish_collector` (ตาม `docker-compose.yml`) รันกระบวนการ Backend
  ทั้งหมด ไม่ใช่แค่ตัวเก็บ SailFish อีกต่อไป — ชื่อ container เป็นชื่อประวัติศาสตร์ที่ยังไม่ได้
  เปลี่ยน เพราะระบบตอนนี้รวมทั้ง SailFish collector, Hawkcast ingest, telemetry pipeline,
  archive/retention และ history API ไว้ในโปรเซสเดียว
- Telemetry ความถี่สูง (ตำแหน่ง GPS, ข้อมูลลม) จาก **ทั้ง SailFish และ Hawkcast** เข้า
  Common Telemetry Pipeline เดียวกัน (`backend/app/telemetry_pipeline.py`) แล้วเขียนลง
  Local PostgreSQL ก่อนเป็นอันดับแรก — ไม่เขียนตรงไป Supabase ต่อ packet อีกต่อไป
- หน้า `/public` อ่านเฉพาะข้อมูลที่อนุญาตผ่าน backend `/public/*` (Local PostgreSQL
  metadata) + Firebase RTDB สำหรับ live telemetry — **ไม่มี Supabase อยู่ใน critical
  path ของหน้าสาธารณะอีกต่อไป** (ดูหัวข้อ "หน้าสาธารณะ — ไม่พึ่ง Supabase" ด้านล่าง)
  และไม่แสดงพิกัดเรือ

## สถาปัตยกรรม Firebase + Local PostgreSQL (CLOSEOUT — Supabase CRITICAL = 0)

**สถานะ: Firebase Auth เป็น authoritative session เพียงหนึ่งเดียวแล้ว** — Supabase Auth
ไม่ได้ใช้สำหรับ login/session/role อีกต่อไป (ดู "Login / Session" ด้านล่าง) กราฟแนวโน้มลม
ย้ายไป Local PostgreSQL แล้วเช่นกัน (`GET /api/races/{race_cd}/wind-track`) — **ไม่มี
critical-path ใดต้องพึ่ง Supabase SQL อีกแล้ว** ยืนยันด้วย regression test จริง
(`backend/tools/race_lifecycle_regression_test.py`: 15/15 ผ่าน) และ real Firebase
integration test (`backend/tools/firebase_integration_test.py`)

**ข้อจำกัดที่ยังไม่ได้ทดสอบ:** flow login ผ่าน browser จริง (sign-in → session cookie →
dashboard → refresh → logout) ยังไม่มีบัญชีทดสอบจริงให้ลองในเซสชันนี้ — verified เฉพาะ
ระดับ backend HTTP behavior (session mint/reject, `/api/auth/me` accept/reject) และ
code review ของ flow ฝั่ง frontend เท่านั้น ควรทำ browser smoke test จริงก่อน production

**พิสูจน์แล้วบน container จริง:** Backend รันได้ปกติ (`RestartCount: 0`, healthy) โดยที่
**ทั้ง Supabase และเคยเป็น Firebase พร้อมกันก็ยังไม่ล่ม** และเมื่อปิด legacy Supabase
archive worker (default) — **log สะอาดสนิท ไม่มี Supabase 503 traceback เลยแม้แต่บรรทัด
เดียว** ต่างจากก่อนหน้านี้ที่ tracker/history/archive spam error ทุกไม่กี่วินาที

```text
Firebase
├── Auth        — ยืนยันตัวตน (ID token ตรวจฝั่ง backend ด้วย Admin SDK)
└── RTDB        — live-state เท่านั้น: /live/{raceId}/athletes|wind, /raceStatus/{raceId}

ai-brain PostgreSQL (sailfish_archive_postgres)
├── raw_frames                    — raw telemetry ทุก packet
├── telemetry_athlete_readings    — normalized telemetry ทุก packet (source: sailfish|hawkcast)
├── telemetry_wind_readings
└── history/replay                — /api/races/{race_cd}/track, /athletes/{team_cd}/track, /replay

FastAPI (backend/app/)
├── telemetry_pipeline.py  — ingest queue → local_db + live_publisher
├── firebase_live.py       — coalescing publisher → Firebase RTDB (แทน live_sync.py เดิม)
├── firebase_auth.py       — require_firebase_user / require_race_access
├── firebase_init.py       — safe degraded-mode Firebase Admin init
└── health/status          — firebase_available, supabase_available, queue/pending metrics

Vercel Frontend
└── ใช้ Firebase Auth (เพิ่มเติม, คู่ขนานกับ Supabase session) + Firebase RTDB listener
    สำหรับ live + backend history API สำหรับ replay/CSV — ไม่ใช้ Supabase athlete_readings
    โดยตรงอีกต่อไปสำหรับรอบใหม่

Supabase
└── legacy / migration source — ดู "Supabase Dependency Audit" ด้านล่าง
```

### เหตุผลของการย้าย (Incident rationale)

Telemetry ความถี่สูงต้อง**ไม่ใช้ cloud SQL เป็นที่เก็บ raw storage แบบไม่จำกัดอีก**
— นี่คือสาเหตุโดยตรงของเหตุการณ์ Supabase resource exhaustion ก่อนหน้านี้ (ดู
"Common Telemetry Pipeline" ด้านล่างสำหรับรายละเอียดทางเทคนิคเต็ม) Firebase RTDB
ในสถาปัตยกรรมนี้เก็บเฉพาะ **live state ปัจจุบัน** (จำนวนแถวคงที่ตามจำนวนนักกีฬา/รอบที่
active) ไม่ใช่ history — หลักการเดียวกับที่ใช้ตอนย้าย Supabase live path เดิม

### Firebase RTDB Schema

```
/live/{raceId}/athletes/{teamId}
    lat, lon, speed, heading, rank, deviceId, source, capturedAtMs, updatedAt
/live/{raceId}/wind/{instrumentId}
    speed, heading, lat, lon, capturedAtMs, updatedAt
/raceStatus/{raceId}
    updatedAt, active, source, athleteCount
/users/{uid}
    role (admin|coach|viewer)
/racePermissions/{uid}/{raceId}
    true   — per-race grant, checked by require_race_access
```

ไม่มี full GPS history, raw frame, หรือ replay chunk ใน RTDB — ตาราง `/live/*` เป็น
โหนดที่ overwrite ทับด้วยค่าล่าสุดเท่านั้น (`backend/app/firebase_live.py`, coalescing
เหมือน `live_sync.py` เดิมที่เขียนไป Supabase — ตอนนี้เขียนไป RTDB แทน หนึ่ง multi-location
`.update()` ต่อรอบ publish ไม่ใช่หนึ่ง call ต่อนักกีฬา)

### Security Rules

`firebase/database.rules.json` (+ `firebase/firebase.json` สำหรับ `firebase deploy`):

- `.read`/`.write` เป็น `false` ที่ root — ปฏิเสธ default
- Client **เขียนไม่ได้เลย** ทุกโหนด (`.write: false` ทุกที่) — เขียนได้เฉพาะ Admin SDK
  ฝั่ง backend ซึ่ง bypass rules โดยธรรมชาติ
- อ่าน `/live/{raceId}` และ `/raceStatus/{raceId}` ต้อง `auth != null` **และ** เป็น
  `role=admin` หรือมี `racePermissions/{uid}/{raceId} == true` — ไม่ใช้ `auth != null`
  แบบเปิดกว้างทั้งหมด
- ทดสอบด้วย static structural test (`backend/tests/test_firebase_rtdb_rules.py`) —
  **ไม่ใช่** Firebase Local Emulator Suite (ไม่มี Node.js/firebase-tools ในสภาพแวดล้อม
  Python-only session นี้) แนะนำให้รัน `firebase emulators:start --only database` จริง
  ก่อนขึ้น production

### Authorization Model

- Coarse role ผ่าน custom claim/token field `role` (`admin`|`coach`|`viewer`) —
  `require_firebase_user` อ่านจาก decoded ID token
- Per-race grant ผ่าน RTDB node `racePermissions/{uid}/{raceId}` — `require_race_access`
  เช็ค: admin ผ่านเสมอ, role อื่นต้องมี grant ตรงกับ `race_cd` ที่ขอ ไม่เชื่อ `race_cd`
  จาก client โดยไม่ตรวจ

### Backend Live Publisher (`app/firebase_live.py`)

เหมือน `LiveStateAggregator` เดิม (Supabase) ทุกประการในแง่ design: coalesce ต่อ
`(race_cd, team_cd)`/`(race_cd, wind_instrument_cd)` ในหน่วยความจำ, publish ทุก
`FIREBASE_LIVE_SYNC_INTERVAL_MS` (default 350ms), ส่งเฉพาะค่าล่าสุด, ไม่สะสม backlog
เมื่อ Firebase ล่ม, เมื่อกลับมาส่งเฉพาะสถานะปัจจุบัน `app.live_sync.LiveStateAggregator`
(Supabase) **ยังอยู่ในโค้ดเพื่ออ้างอิงย้อนหลัง แต่ไม่ถูกเรียกใช้ใน primary runtime path
อีกต่อไป** (`main.py` ไม่ bind มันแล้ว) migration
`supabase/migrations/202608130001_live_state_decouple_from_readings.sql` จาก session
ก่อนหน้ายังอยู่ในระบบเพื่อความเข้ากันได้ย้อนหลัง แต่**ไม่บล็อก startup การ production
อีกต่อไป**เพราะ live path ไม่ได้พึ่งพา Supabase live_athlete_state/live_wind_state แล้ว

### Firebase Degraded Mode

เหมือน Supabase degraded mode ทุกประการ: `init_firebase()` ไม่ raise เมื่อ credentials
หาย — backend เริ่มทำงานได้ปกติ, `firebase_available=False`, telemetry ยัง ingest ได้
ตามปกติ (ทดสอบจริงบน container: ทั้ง Supabase และ Firebase down พร้อมกัน backend ยัง
`healthy`, `RestartCount: 0`) `/health/status` เพิ่มฟิลด์ `firebase_available`,
`firebase_init_error`, และใน `telemetry.live_publisher`: `firebase_errors_total`,
`firebase_last_success`, `firebase_live_sync_latency_ms`, `pending_live_keys`,
`degraded`

## ส่วนไหนใช้งานอยู่

| ตำแหน่ง | สถานะ | หน้าที่ |
|---|---|---|
| `frontend/` | ใช้งานหลัก | Next.js + TypeScript Dashboard สำหรับ Vercel |
| `backend/` | ใช้งานหลัก | FastAPI Collector + Telemetry Pipeline + ตัวนำเข้าข้อมูลย้อนหลังบน `ai-brain` |
| `hawkcast-bridge-v2.1/` | ใช้งานหลัก | Hawkcast Extension Bridge (tokenless, trusted-network-only), รันด้วย `hawkcast-bridge.service` พอร์ต 8090 — ต้อง `sudo tools/setup-hawkcast-bridge-env.sh` ก่อน start ครั้งแรก (ดูหัวข้อ Hawkcast Integration) |
| `external/hawkcast-extension/` | ใช้งานหลัก | Chrome extension (unpacked source) — **ยังไม่ commit เข้า git repo นี้** ระหว่างตัดสินใจว่าจะ vendor เข้ามาหรือเก็บแยกเป็น external component (ดูหัวข้อ Hawkcast Integration) |
| `supabase/` | ใช้งานหลัก | PostgreSQL schema, RLS, RPC สาธารณะ, live state และ Cron cleanup (ไม่ใช่ full telemetry archive) |
| `sailfish-inspector-extension/` | เครื่องมือวิเคราะห์ | Chrome/Edge Extension สำหรับจับ REST/WebSocket และค้นหา protocol |
| `tools/sailfish-network-inspector.user.js` | เครื่องมือสำรอง | Userscript สำหรับจับ network จาก DevTools/หน้า SailFish |
| `tools/USERSCRIPT-IPHONE.md` | เอกสารเครื่องมือ | วิธีใช้ Userscript บนอุปกรณ์ที่รองรับ |
| `EXAMPLE-ILCA4-RUNTIME-SCHEMA-TH.md` | เอกสารอ้างอิง | ตัวอย่างโครงสร้างข้อมูลที่จับได้ |
| `HANDOFF-SAILFISH-COLLECTOR-TH.md` | เอกสารอ้างอิง | บันทึกการส่งต่องาน Collector และ protocol |

## ส่วนไหนไม่ใช้ในระบบใหม่

| ตำแหน่ง/บริการ | สถานะ |
|---|---|
| `old-extension/` | Extension รุ่นเก่า เก็บไว้เปรียบเทียบ ไม่ใช้กับ Collector ปัจจุบัน |
| `oldgs/` | งาน Google Apps Script เดิม ไม่ใช่ส่วนของระบบใหม่ และไม่ได้ commit ใน repository |
| Google Apps Script URL เดิม | ไม่อยู่ใน data flow ใหม่ |
| Cloudflare Tunnel | ไม่ใช้เชื่อม Vercel กับ Backend |
| `device_cd` เป็นรหัสนักกีฬา | ไม่ใช้เป็นตัวระบุคน เพราะอุปกรณ์หนึ่งชิ้นอาจผูกกับหลายทีม |
| Raw payload บน Frontend | ไม่เปิดให้สมาชิกหรือบุคคลทั่วไปอ่าน |

Extension และ Userscript ไม่ต้องเปิดค้างไว้ในวันใช้งานจริง เมื่อ Backend decoder
รองรับข้อมูลนั้นแล้ว เครื่องมือเหล่านี้ใช้เฉพาะตอนค้นหา schema หรือแก้ protocol
ที่ SailFish เปลี่ยนแปลง

## หน้าเว็บทำอะไร

### หน้าที่ต้องเข้าสู่ระบบ

| URL | ชื่อหน้า | ผู้ใช้ | หน้าที่ |
|---|---|---|---|
| `/login` | เข้าสู่ระบบ | ทุกคน | Login ด้วย Supabase Auth |
| `/overview` | ภาพรวมการแข่งขัน | Viewer/Admin | รอบที่กำลังใช้งาน ลมล่าสุด จำนวนนักกีฬา และสถานะ Collector |
| `/live` | การแข่งขันสด | Viewer/Admin | แผนที่ ตารางลม และตารางทิศของนักกีฬา |
| `/history` | ผลการแข่งขันย้อนหลัง | Viewer/Admin | แสดงเฉพาะรายการที่มีรอบเริ่มและจบแล้ว, กรองประเภท, นำเข้าทั้งประเภทหรือเลือกรายรอบ และเล่นข้อมูลย้อนหลัง |
| `/compare` | เปรียบเทียบนักกีฬา | Viewer/Admin | เปรียบเทียบ SOG, COG, มุมเทียบลม และ VMG |
| `/control` | ควบคุมการเก็บข้อมูล | Admin | เลือกรายการ, Sync หารอบใหม่, Filter ประเภท, เปิด/ปิด Public ตามตัวกรอง และ Arm/Start/Stop/Retry รายรอบ |
| `/quality` | ตรวจสอบคุณภาพข้อมูล | Admin | ข้อมูลล่าช้า ข้อมูลขาด reconnect decoder error และอุปกรณ์ซ้ำ |
| `/settings` | ตั้งค่าระบบ | Admin | เปิดหรือปิด Public ระดับรายการ และดูสถานะประเภท/รอบ |

### หน้าสาธารณะ

| URL | การเข้าถึง | หน้าที่ |
|---|---|---|
| `/public` | ไม่ต้อง Login | ดูทุกประเภทในรายการที่ Admin เปิด Public โดยไม่มีพิกัดเรือ |

### หน้าสาธารณะ — ไม่พึ่ง Supabase (2026-08-14)

เดิมหน้า `/public` เรียก Supabase RPC (`get_public_race_catalog`,
`get_public_race`, `get_public_race_wind`, `get_public_wind_history`,
`get_public_athlete_history`) ตรงจาก browser — พังสนิทหลัง Supabase project
ถูกปิด (`net::ERR_NAME_NOT_RESOLVED`) เพราะเป็น Supabase dependency จุดสุดท้าย
ที่เหลือในระบบ ตอนนี้ทั้งหมดย้ายมาเป็นสถาปัตยกรรมนี้:

```
Public Frontend (/public)
   │
   ├─ Catalog + race metadata + roster  → Backend GET /public/catalog, /public/race
   │                                        (Local PostgreSQL, ไม่ต้อง login)
   │
   ├─ Live telemetry (สถานะ 50)          → Firebase RTDB /live/{raceCd} อ่านตรงจาก
   │                                        browser (เหมือนหน้า Live ที่ login แล้ว)
   │                                        กันด้วย rule เฉพาะ publicRaces/{raceId}
   │
   └─ ผลย้อนหลัง/Replay (สถานะ 99)       → Backend GET /public/archive/athlete-history
                                             (Local PostgreSQL archive tables, มีอยู่แล้ว
                                             จาก session ก่อนหน้า ไม่ได้แก้ในรอบนี้)

Supabase: ไม่ใช้เลยในเส้นทางนี้
```

**Visibility semantics** (ย้ายมาจาก RPC เดิมทุกจุด, ดู
`backend/app/public.py`):
- `matches.is_public` ต้องเป็นจริงเสมอ
- โหมด **live**: `race_classes.public_live_enabled` และรอบสถานะ `10`/`50`
  (หรือรอบ `99` ล่าสุดของ match+class เดียวกัน ถ้ายังไม่มีรอบ `10`/`50` รอบใหม่ —
  ใช้แสดง "รอรอบถัดไป")
- โหมด **history**: `race_classes.public_history_enabled` และรอบสถานะ `99`
  ที่ `history_imported_at` หรือ `archived_at` ถูกตั้งค่าแล้ว
- `/public/race?race_cd=` ปฏิเสธ (404) ทุกรอบที่ไม่ผ่านเงื่อนไขข้างต้น —
  ไม่มีทาง fallback ไป endpoint อื่นที่หลุด visibility check นี้

**Firebase RTDB public-live rule** (`firebase/database.rules.json`):
เพิ่ม node `/publicRaces/{raceId}` (boolean, เขียนได้เฉพาะ Admin SDK) และแก้
`/live/{raceId}`'s `.read` เป็น:
```
(auth != null && (role === 'admin' || racePermissions[uid][raceId] === true))
  || publicRaces[raceId] === true
```
คือ**อ่านแบบไม่ login ได้เฉพาะรอบที่ backend ตั้งค่า `publicRaces/{raceId}: true`
ไว้จริง** ไม่ใช่ `.read: true` แบบเปิดทุกรอบ — Coach/Admin ที่ login แล้วยังเข้าถึง
รอบที่ตนมีสิทธิ์ได้เหมือนเดิมทุกประการ ฝั่งเขียนยังเป็น `.write: false` ทุก node
เหมือนเดิม (Admin SDK เท่านั้น)

`backend/app/public.py`'s `PublicVisibilitySync` เป็น background task (poll ทุก
15 วินาที) คอยเทียบรายการรอบที่ผ่าน visibility check ("live" mode) กับ
`/publicRaces` ใน RTDB แล้ว sync ให้ตรงกันเสมอ — เพราะ RTDB security rules
มองเห็นได้แค่ข้อมูลใน RTDB เอง query Local PostgreSQL ตรงๆ จาก rule ไม่ได้

**ทดสอบ rule จริง**: `backend/tools/firebase_rules_public_live_test.py` รันกับ
Firebase Local Emulator Suite จริง (ไม่ใช่ Admin SDK ที่ bypass rule เสมอ) ยืนยัน
ครบ 6 เคส: anonymous อ่านรอบ public ได้, อ่านรอบ private ไม่ได้, coach ที่มีสิทธิ์
อ่านรอบ private ของตัวเองได้, เขียนได้ 0 กรณี (ทั้ง anonymous และ coach)

**ข้อจำกัดที่ตั้งใจตัดออก**: กราฟลม/ทิศประวัติแบบ time-series ระหว่างการแข่งขันสด
(เดิมมาจาก `get_public_wind_history`, poll ทุก 1 วินาที) ถูกตัดออกเพราะ RTDB
ไม่ใช่ time-series store — แสดงค่าลมปัจจุบันแบบ real-time แทน (เหมือนหน้า Live ที่
login แล้ว) ตารางนักกีฬาระหว่างแข่งขันสดก็แสดงแค่ COG/ความเร็วปัจจุบัน ไม่มี
มุมเทียบลม/VMC (ค่าพวกนี้คำนวณจาก wind-relative ที่ RTDB ไม่ได้ publish ไว้ —
เหมือนพฤติกรรมหน้า Live ที่ login แล้วทุกประการ) ค่าพวกนี้ยังแสดงครบเหมือนเดิมสำหรับ
โหมดย้อนหลัง (history) ซึ่งอ่านจาก Local PostgreSQL archive ที่มีค่าคำนวณไว้แล้ว

หน้า Live ทั้งแบบสมาชิกและสาธารณะมีสองตาราง:

1. ตารางลมและทิศ เลือกช่วง **เวลาจริง, 3 นาที, 5 นาที หรือ 10 นาที**
2. ตารางนักกีฬา แสดง **เลขใบเรือ, ชื่อ, COG, SOG และทิศทุ่น − COG**

ค่าทิศของนักกีฬาที่แสดงคำนวณดังนี้:

```text
ทิศทุ่น − COG = wrapTo180(wind_from_direction - COG)
```

ผลลัพธ์อยู่ระหว่าง `-180°` ถึง `180°` เพื่อแสดงด้านของแนวลม ส่วน COG
คือทิศทางการเคลื่อนที่เหนือพื้น ไม่ใช่ทิศหัวเรือ

## ลำดับการทำงานของการแข่งขัน

1. Admin เปิดหน้า **ควบคุมการเก็บข้อมูล**
2. กดค้นหารายการจาก SailFish
3. เลือกรายการแล้วกด Sync รอบการแข่งขัน
4. Backend บันทึกรอบทุกสถานะลง Supabase โดยยังไม่เริ่มเก็บข้อมูล
5. เลือก **ทุกประเภท** หรือเลือกประเภทเรือ แล้วกดปุ่ม Public ที่อยู่ข้างตัวกรอง ปุ่มนี้ควบคุมทุกประเภทที่กำลังแสดงอยู่
6. รอบสถานะ `10` แสดงเป็น **รอเริ่มการแข่งขัน**
7. เมื่อเจ้าของสนามกด Start ใน SailFish แล้ว Admin กดตรวจสถานะอีกครั้ง
8. Admin กดเตรียมเก็บในรอบที่ต้องการ; รอบสถานะ `50` จึงแสดงเป็น **กำลังแข่งขัน** และ Collector เก็บข้อมูล
9. รอบสถานะ `99` แสดงเป็น **จบการแข่งขันแล้ว** และหยุดแสดงข้อมูล Live ของรอบนั้น โดยหน้าสาธารณะรอรอบถัดไปของประเภทเดียวกัน
10. Admin ไปหน้า History เลือกรอบเดียวหรือหลายรอบที่จบแล้วและสั่งนำเข้า
11. เมื่อ import สำเร็จ รอบจึงพร้อมแสดงใน History; ระบบไม่นำเข้าอัตโนมัติหลัง Finish

หน้าผลย้อนหลังเริ่มจากโหลดรายการแข่งขันทั้งหมดจาก SailFish เลือกรายการ แล้วกด
โหลดประเภทและรอบ ระบบจะแสดงเฉพาะประเภทที่มีรอบจบ เมื่อเลือกประเภทเรือแล้ว
จึงแสดงเฉพาะรอบที่เริ่มและจบจริงสำหรับนำเข้าทีละรอบหรือนำเข้าทั้งประเภท หลัง
นำเข้าสำเร็จ Admin ต้องกด **เปิดผลย้อนหลังให้คนทั่วไปดู** ของประเภทนั้น การเปิด
History นี้ไม่เปิดการถ่ายทอดสดของประเภทเดียวกันโดยอัตโนมัติ

Collector มีสถานะ:

```text
ยังไม่เริ่ม → เตรียมพร้อม → รอเริ่ม → กำลังเก็บ → กำลังจบ → เสร็จแล้ว/ผิดพลาด
```

เมื่อ WebSocket หลุด Collector จะ reconnect แบบ exponential backoff,
subscribe ใหม่ และใช้ unique keys ป้องกันข้อความซ้ำหลัง restart

## ข้อมูลที่เก็บ

ข้อมูลแบ่งเป็นสองฝั่งตามสถาปัตยกรรม Local-PostgreSQL-first: **Supabase** เก็บ metadata
และ live/current state เท่านั้น ส่วน **Local PostgreSQL** (`sailfish_archive_postgres`,
`127.0.0.1:5433` บน `ai-brain`) เป็นแหล่งเก็บ telemetry แบบละเอียดทุก packet และเป็น
source of truth สำหรับ replay/history

### Supabase — Metadata (control plane)

- `matches` — รายการการแข่งขัน
- `race_classes` — ประเภทเรือ
- `races` — รอบการแข่งขัน
- `teams` — นักกีฬา/ทีม/เลขใบเรือ
- `devices` — อุปกรณ์
- `wind_instruments` — ทุ่นหรือเครื่องวัดลม
- `history_imports` — งานนำเข้าข้อมูลย้อนหลัง (SailFish REST history)
- `audit_logs` — การสั่งงานและการเข้าถึงที่ต้องตรวจสอบ
- `data_quality_events` — ปัญหาคุณภาพข้อมูล
- `collector_status` — สถานะ Collector

### Supabase — Live state เท่านั้น (ไม่ใช่ full telemetry archive อีกต่อไป)

- `live_athlete_state` — **หนึ่งแถวต่อนักกีฬาต่อรอบ** อัปเดตทับด้วยค่าล่าสุด ไม่โต
  ตามจำนวน packet (coalesced upsert ทุก `LIVE_SYNC_INTERVAL_MS`)
- `raw_messages` — เดิมเก็บ raw payload ทุก packet โดย **ไม่มีการลบตาม `expires_at`
  จริง** (ช่องโหว่ที่ทำให้ Supabase เต็มจนเกิดเหตุการณ์ resource exhaustion) ปัจจุบัน
  **ปิดโดย default** ผ่าน `SUPABASE_RAW_MESSAGES_ENABLED=false` — raw frame ทุกตัวเข้า
  Local PostgreSQL (`raw_frames`) แทน Supabase ไม่ใช่ปลายทางหลักของ raw telemetry อีกต่อไป

### Local PostgreSQL — Telemetry เต็มรูปแบบ (source of truth สำหรับ replay/history)

ตารางจริงตาม `backend/archive_schema.sql`:

- `raw_frames` — raw WebSocket/Hawkcast frame ทุกตัว (`race_cd`, `source`, `topic`,
  `phase`, `payload`, `received_at`) แทนที่ Supabase `raw_messages` เป็นปลายทาง default
- `telemetry_athlete_readings` — SOG, COG, พิกัด และค่าที่คำนวณรายคน ทุก packet จริง
  มีคอลัมน์ `source` (`sailfish` หรือ `hawkcast`) เพื่อรวมสองแหล่งในตารางเดียว
- `telemetry_wind_readings` — ความเร็วลม ทิศลม และตำแหน่งทุ่น ทุก packet จริง
- `ranking_snapshots` — snapshot อันดับ (optional, ยังไม่ได้ใช้งานทุก path)
- `ingestion_metadata` — สถานะการนำเข้าต่อ `(race_cd, source)` สำหรับ health/diagnostics
- `athlete_readings`, `wind_readings` (ตารางเดิม) — ปลายทาง **cold archive** ที่
  `ArchiveManager` ย้ายข้อมูลเก่าจาก Supabase มาเก็บ แยกจากตาราง `telemetry_*` ข้างบน
  ซึ่งเป็นปลายทาง **live write path** ของ pipeline ใหม่ — สองระบบทำงานอิสระกัน
  ใช้ Postgres instance เดียวกัน `HistoryImportManager` (การนำเข้าผลย้อนหลังจาก
  SailFish REST history) เขียนเข้าตารางเดียวกันนี้ (`athlete_readings`/
  `wind_readings`) ไม่ใช่ `telemetry_*` — จึงต้องกรองคอลัมน์ให้ตรงกับ schema
  ของตารางนี้เท่านั้น (`app/history.py`: `ATHLETE_READING_COLUMNS`/
  `WIND_READING_COLUMNS`) ไม่ใช้ shape ดิบจาก decoder ตรงๆ (ซึ่งมี
  `raw_runtime` ที่ตารางนี้ไม่มีคอลัมน์รองรับ — root cause ของ production
  incident วันที่ 2026-08-13 ที่ import ล้มเหลวด้วย `UndefinedColumnError`)
  — ทั้งสองตารางมี unique index เพิ่ม (`race_cd,team_cd,captured_at_ms` /
  `race_cd,wind_instrument_cd,captured_at_ms`, ดู
  `backend/migrations/0001_archive_readings_id_default.sql`) เพื่อให้ retry
  การนำเข้าเป็น idempotent ผ่าน `ON CONFLICT` และ `id` มี sequence default
  เพิ่มให้ (ของเดิมไม่มี เพราะ `ArchiveManager` ใส่ id เดิมจาก Supabase เสมอ
  แต่แถวจาก history import ไม่มี id ต้นทางแบบนั้น)
- Import สำเร็จแล้วต้องตั้ง `races.archived_at` เสมอ (ไม่ใช่แค่
  `history_imported_at`) — หน้า Replay/ดาวน์โหลด CSV บน frontend
  (`race-dashboard.tsx`) ใช้ `race.archived_at` ตัดสินใจว่าจะอ่านข้อมูลจาก
  `/archive/athlete-history` (cold, มีข้อมูลจริง) หรือ
  `/api/races/{raceCd}/track` (live telemetry, ว่างเปล่าสำหรับรอบที่ไม่เคย
  capture สด) — ถ้าลืมตั้งค่านี้ Replay/CSV จะว่างเปล่าเงียบๆ แม้ import
  สำเร็จแล้วก็ตาม

Unique key ของนักกีฬาใน `telemetry_athlete_readings` คือ
`race_cd + team_cd + captured_at_ms + source` และของลมคือ
`race_cd + wind_instrument_cd + captured_at_ms + source`

## Common Telemetry Pipeline

โค้ดใน `backend/app/`:

```text
SailFish collector ─┐
                     ├→ TelemetryPipeline.ingest_athlete/ingest_wind/ingest_raw()
Hawkcast ingest ─────┘        (backend/app/telemetry_pipeline.py)
                               │
                          TelemetryQueue (backend/app/telemetry_queue.py)
                          bounded asyncio.Queue, high priority (ตำแหน่ง/อันดับ)
                          กับ low priority (raw frame) แยกกัน — คิวเต็มจะ drop
                          ไม่ block และไม่โตไม่จำกัด
                               │
                    ┌──────────┴───────────┐
                    ▼                      ▼
          LocalTelemetryWriter    LiveStateAggregator
          (backend/app/local_db.py)  (backend/app/live_sync.py)
          batch insert → Local PG    coalesce ต่อ (race_cd, team_cd) แล้ว
                                      publish ค่าล่าสุดเท่านั้นไป Supabase
```

### Batch write เข้า Local PostgreSQL

Flush เมื่อถึงอย่างใดอย่างหนึ่งก่อน (hybrid):

- ขนาด batch ถึง `TELEMETRY_BATCH_SIZE` (default 200 แถว) หรือ
- เวลาผ่านไป `TELEMETRY_FLUSH_INTERVAL_MS` (default 150ms)

### Live-state coalescing ไป Supabase

- `LiveStateAggregator` เก็บค่าล่าสุดต่อ `(race_cd, team_cd)` **และ** `(race_cd,
  wind_instrument_cd)` ในหน่วยความจำ ไม่ใช่คิว — publish ทั้งนักกีฬาและลม
- Publish ทุก `LIVE_SYNC_INTERVAL_MS` (default 350ms) โดยส่งเฉพาะค่าล่าสุดต่อคีย์ —
  ถ้ามี 10 packet มาระหว่าง publish รอบเดียว ส่งไป Supabase แค่ 1 แถวต่อคน ไม่ใช่ 10
- ตาราง `live_athlete_state` และ `live_wind_state` จึงมีจำนวนแถวคงที่ตามจำนวนนักกีฬา/
  ทุ่นลม ไม่โตตามเวลา

**สำคัญ — ต้องรัน Supabase migration ก่อนใช้งานจริง:** schema เดิมของ
`live_athlete_state`/`live_wind_state` (จาก `202607280001_initial_schema.sql`)
มีคอลัมน์ `reading_id` เป็น `NOT NULL` foreign key ไปที่ `athlete_readings.id`/
`wind_readings.id` — เดิมตารางนี้ถูกเติมด้วย Postgres trigger ตอน insert เข้า
`athlete_readings`/`wind_readings` ไม่ใช่จาก application code เมื่อ pipeline ใหม่
เลิกเขียน `athlete_readings`/`wind_readings` ใน Supabase ไปแล้ว การ upsert ของ
`LiveStateAggregator` จึงไม่มีค่า `reading_id` ที่ถูกต้องจะใส่ และจะ fail ด้วย
constraint violation ทุกครั้งที่ Supabase พร้อมใช้งาน — bug นี้ไม่ถูกจับได้ตอน
เขียนโค้ดครั้งแรกเพราะ Supabase ล่มอยู่ตลอด session นั้น (ทดสอบผ่านแค่ fake
repository) ตรวจพบและแก้ระหว่าง production validation session ถัดมา แก้โดย
migration `supabase/migrations/202608130001_live_state_decouple_from_readings.sql`
(ทำ `reading_id` เป็น nullable และลบ FK) **ต้องรัน migration นี้กับ Supabase จริง
ก่อนที่ live-state sync จะทำงานได้เมื่อ Supabase กลับมาใช้งานได้** — ยังไม่เคย
ทดสอบกับ Supabase จริงเพราะ Supabase ยังไม่กลับมาใช้งานได้ตลอดช่วงพัฒนานี้

### Degraded mode เมื่อ Supabase มีปัญหา

เหตุการณ์เดิม (Supabase คืน `503`) ทำให้ FastAPI lifespan โยน exception ตอน startup
จน Docker restart loop ไม่รู้จบ — ตอนนี้แก้แล้ว:

- Startup bootstrap query ห่อด้วย try/except; ถ้า Supabase ใช้ไม่ได้ตอน startup
  Backend ยัง**เริ่มทำงานได้ปกติ** ในสถานะ degraded (ดู `/health/status`)
- Background task ลอง sync รอบที่ active ซ้ำแบบ exponential backoff
  (`SUPABASE_RETRY_MIN_SECONDS` ถึง `SUPABASE_RETRY_MAX_SECONDS`)
- การเก็บ telemetry เข้า Local PostgreSQL ไม่ขึ้นกับ Supabase เลย ยังทำงานต่อได้แม้
  Supabase ล่มทั้งหมด
- `LiveStateAggregator` เมื่อ publish ไม่สำเร็จ จะ backoff และเก็บเฉพาะค่าล่าสุดต่อคีย์ไว้
  **ไม่สะสม backlog ค่าเก่า** — เมื่อ Supabase กลับมา จะ publish "สถานะปัจจุบัน" ไม่ใช่
  "ทุกค่าที่พลาดไประหว่างที่ล่ม"

### ผลทดสอบ latency (จาก perf test ในสภาพแวดล้อม dev, ไม่ใช่ SLA)

รันด้วย `backend/tools/telemetry_perf_test.py` ที่จำลอง 50 devices × 1Hz/5Hz บน Local
Postgres จริง (`sailfish_archive_postgres`) และ Supabase จำลอง — เป้าหมายภายในคือ
end-to-end (source packet → Supabase live-state) ไม่เกิน ~1 วินาที p95 ผลที่วัดได้ใน
การรันครั้งล่าสุด: ingest acceptance ~0.01–0.06ms, local write ~15–22ms,
live publish ~21ms + คิวรอ coalescing สูงสุด `LIVE_SYNC_INTERVAL_MS` (~350ms)
รวมประมาณ **~370ms worst case ในสภาพแวดล้อมทดสอบ** — ตัวเลขนี้เป็นผลวัดจาก
perf test เท่านั้น ไม่ใช่ SLA ที่รับประกันในโปรดักชันจริงซึ่งมี network latency ของ
Supabase จริงเพิ่มเข้ามา

### Retention

- `LOCAL_TELEMETRY_RETENTION_DAYS` (default 30) — อายุสูงสุดของ
  `telemetry_athlete_readings` / `telemetry_wind_readings` ใน Local PostgreSQL
- `LOCAL_RAW_RETENTION_DAYS` (default 14) — อายุสูงสุดของ `raw_frames`
- Purge รันเป็น background task ของ pipeline เอง (`TelemetryPipeline._retention_loop`,
  ทุก 1 ชั่วโมง) **ไม่ขึ้นกับ Supabase หรือ startup path ที่พึ่ง Supabase เลย**
- ค่าเก่าจาก Supabase (`athlete_readings`/`wind_readings` เดิม) ยังใช้
  `RAW_RUNTIME_CLEAR_AFTER_HOURS` และ `ARCHIVE_AFTER_DAYS` ตามเดิมผ่าน `ArchiveManager`
  ซึ่งเป็นคนละระบบกับ retention ของ Local-first pipeline ข้างบน

### ช่องว่างความเข้ากันได้กับ Frontend ที่พบระหว่าง validation (ยังไม่แก้)

`frontend/src/components/race-dashboard.tsx` สำหรับรอบที่ **ยังไม่ archived**
(`race.archived_at` เป็น false) query ตาราง Supabase `athlete_readings` โดยตรง
เพื่อแสดง replay ย้อนหลังและ export CSV — ตารางนี้ **ไม่มีการเขียนข้อมูลใหม่เข้าไป
อีกต่อไป** เพราะ pipeline ใหม่เขียนเข้า Local PostgreSQL (`telemetry_athlete_readings`)
แทน ผลคือ: รอบที่เก็บข้อมูลด้วย pipeline ใหม่จะ**แสดงผลย้อนหลังว่างเปล่า**ในหน้านี้
จนกว่า Frontend จะถูกแก้ให้เรียก `/api/races/{race_cd}/track` แทน — เป็นงานที่
**ยังไม่ได้ทำ** เพราะ session นี้ระบุห้ามแก้/deploy Frontend โดยไม่จำเป็น
`live_athlete_state`/`live_wind_state` (สถานะสด, real-time subscription) ยังใช้งานได้
ปกติเพราะเป็นคนละ code path (ดูหัวข้อ Live-state coalescing ด้านบน)

## Hawkcast Integration

```text
Hawkcast Website (งานสาธารณะ, เลือก Event/Heat)
        ↓
Browser Extension (จับคู่อุปกรณ์ GPS กับนักกีฬาตาม ranking/athlete_id)
        ↓  ไม่มี token (Bridge เชื่อ network position อย่างเดียว)
Hawkcast Bridge :8090 (uvicorn, source: hawkcast-bridge-v2.1/)
        ↓  POST พร้อม X-Hawkcast-Internal-Token (HAWKCAST_YRAT_TOKEN)
POST /internal/hawkcast/ingest  (backend/app/hawkcast.py, HAWKCAST_INTERNAL_TOKEN)
        ↓
Common Telemetry Pipeline (เหมือน SailFish, tag source="hawkcast")
        ↓
Local PostgreSQL → Firebase RTDB → Frontend
```

### Security model (2026-08-14 — tokenless Extension→Bridge)

**Extension → Bridge เป็น tokenless โดยตั้งใจ.** เดิม Extension เก็บ
`HAWKCAST_BRIDGE_TOKEN` ไว้ใน `chrome.storage.local` ซึ่งหมายความว่า secret จริง
อยู่ในพื้นที่เก็บของ browser extension — เปลี่ยนมาให้ Bridge เชื่อ **ตำแหน่งบนเครือข่าย**
แทน shared secret: **Bridge ต้องเข้าถึงได้เฉพาะจาก Tailscale/LAN ที่เชื่อถือได้เท่านั้น
ห้ามเปิดสู่อินเทอร์เน็ตสาธารณะหรือผ่าน Tailscale Funnel เด็ดขาด** (Funnel proxy เฉพาะ
พอร์ต 8000 ของ backend เท่านั้น ไม่เคยรวมพอร์ต 8090 — ตรวจแล้วด้วย
`tailscale funnel status`) หาก network boundary นี้รับประกันไม่ได้ ห้ามรัน service นี้
เพราะไม่มี authentication ชั้นแอปพลิเคชันเหลืออยู่เลยที่ endpoint เหล่านี้

**Bridge → Backend ยังคง authenticated เหมือนเดิม** (`HAWKCAST_YRAT_TOKEN` ฝั่ง Bridge
ต้องตรงกับ `HAWKCAST_INTERNAL_TOKEN` ฝั่ง backend, ตรวจด้วย `hmac.compare_digest`) —
ด่านนี้ข้าม trust boundary จริง (จากโปรเซส Bridge ไปยัง backend ที่ถือข้อมูลการแข่งขันจริง)
จึงยังต้องมี secret **ห้าม publish ค่า token จริงที่ไหนก็ตาม** และ **Extension ต้องไม่มีทาง
รู้ค่า `HAWKCAST_YRAT_TOKEN`/`HAWKCAST_INTERNAL_TOKEN` เลย** (ตรวจแล้วด้วย static grep
ทั้ง extension source และ regression test)

**เพิ่มใหม่: Bridge → Backend forwarding.** เดิม `hawkcast-bridge-v2.1/hawkcast_bridge.py`
เก็บ/cache ข้อมูลไว้ในหน่วยความจำของตัวเองเท่านั้น ไม่เคย forward อะไรไปที่ backend เลย
แม้ systemd unit จะมี `HAWKCAST_YRAT_URL`/`HAWKCAST_YRAT_TOKEN` เตรียมไว้ก็ตาม —
`_forward_to_yrat()` ใหม่ POST รายการ `type=gps` ที่ accept แล้วไปที่
`HAWKCAST_YRAT_URL` พร้อม header `X-Hawkcast-Internal-Token` แบบ best-effort (fire via
`asyncio.create_task`, ไม่บล็อก response ของ Extension, backend ล่มไม่ทำให้ ingest
จาก Extension ล้มเหลว)

### Service (systemd, EnvironmentFile model)

- `hawkcast-bridge.service` รัน `uvicorn example_main:app --host <tailscale-ip> --port
  8090` — **bind เฉพาะ tailnet interface ของเครื่องนี้เท่านั้น ไม่ใช่ `0.0.0.0`**
  (ตรวจแล้วผ่าน `ss -lntp`/`tailscale ip -4` ก่อนตั้งค่า)
- Secret (`HAWKCAST_YRAT_URL`/`HAWKCAST_YRAT_TOKEN`) ย้ายออกจากไฟล์ unit ที่ทุกคนอ่านได้
  (`-rw-r--r--`) ไปอยู่ `/etc/hawkcast-bridge.env` (mode `600`, `root:root`) แล้วอ้างด้วย
  `EnvironmentFile=` แทนการฝัง plaintext ในไฟล์ `.service`
- ตั้งค่าด้วย `sudo tools/setup-hawkcast-bridge-env.sh` — สคริปต์อ่านค่า
  `HAWKCAST_INTERNAL_TOKEN` ที่มีอยู่แล้วใน `backend/.env` มาเขียนซ้ำเป็น
  `HAWKCAST_YRAT_TOKEN` ใน `/etc/hawkcast-bridge.env` (รับประกันว่าทั้งสองฝั่งตรงกันเสมอ
  โดยไม่ต้อง copy/paste ค่าเอง และไม่ print ค่าออกมาเลย) แล้วเขียน unit ใหม่ทั้งไฟล์แบบไม่มี
  secret ฝังอยู่

```bash
# ตั้งค่าครั้งแรก / rotate token ใหม่
sudo tools/setup-hawkcast-bridge-env.sh
sudo systemctl daemon-reload
sudo systemctl restart hawkcast-bridge

# สถานะ/log
systemctl status hawkcast-bridge --no-pager
journalctl -u hawkcast-bridge -n 100 --no-pager
journalctl -u hawkcast-bridge -f

# ตรวจ Bridge เอง (tokenless — ไม่ต้องส่ง header ใดๆ)
curl -s http://<tailscale-ip>:8090/api/hawkcast/status | jq
```

### Troubleshooting

- **401 จาก `/internal/hawkcast/ingest`**: `HAWKCAST_YRAT_TOKEN` (Bridge) กับ
  `HAWKCAST_INTERNAL_TOKEN` (backend `.env`) ไม่ตรงกัน — รัน
  `tools/setup-hawkcast-bridge-env.sh` ใหม่แล้ว restart ทั้งสอง service (bridge +
  `docker compose up -d --force-recreate sailfish-collector`)
- **422 จาก Extension ไปที่ Bridge**: รูปแบบ payload จาก Extension เปลี่ยน —
  `/api/hawkcast/ingest` เป็น tolerant endpoint อยู่แล้ว (รับได้ทั้ง batch/single item,
  ignore field แปลกๆ) แต่ body ต้องยังเป็น JSON object/array ที่ valid
- **Bridge เข้าไม่ได้จาก Extension**: เช็คว่า `serverUrl` ใน Extension options ชี้ไปที่
  tailscale IP ของเครื่องถูกต้อง (`http://<tailscale-ip>:8090/api/hawkcast/ingest`) และ
  เครื่องที่รัน Extension อยู่ใน tailnet/LAN เดียวกันจริง
- **HawkCast แสดงความเร็ว/COG บนเว็บต้นทางแต่ YRAT แสดง "—" (แก้แล้ว 2026-08-14)**:
  root cause เดิมคือ `app/hawkcast.py::_normalize` บังคับให้ทุก GPS reading ต้องมี
  ranking-joined `athlete` object ก่อนถึงจะ accept แถวนั้น — ตรวจกับข้อมูลจริงจาก
  production (109,502 GPS packets) พบว่า **22.5% ถูก drop ทิ้งทั้งแถว** (รวมค่า
  speed/heading ที่ถูกต้องอยู่แล้วด้วย) เพราะ ranking ของ device นั้นยังมาไม่ถึง —
  ไม่ใช่ปัญหา field mapping/unit ผิด (แถวที่ accept ได้ sog_knots/cog_degree ถูกต้อง
  100% เสมอ) แก้โดยแยก canonical telemetry (lat/lon/speed/heading) ออกจาก identity
  enrichment (rank/sail_no/name) อย่างเด็ดขาด — telemetry ไม่ต้องรอ ranking อีกต่อไป
  ยืนยันแล้วว่า drop เหลือ 0/115,871 หลังแก้ (real production data เดียวกัน)
- **Athlete ปรากฏใน roster แต่ค่าติดค้าง (stale)**: ถ้าเห็นก่อน 2026-08-14 อาจเป็น
  entry เก่าที่ key ด้วย `hawkcast:{athlete_id}` (scheme เดิม) ที่หยุดอัปเดตแล้วเพราะ
  โค้ดใหม่เขียนไปที่ `hawkcast:device:{device_id}` แทน — entry เก่าจะไม่ถูกลบอัตโนมัติ
  จาก Firebase RTDB (ไม่มีการ backfill/cleanup ย้อนหลัง) แต่จะไม่อัปเดตอีกและไม่ส่งผลต่อ
  การทำงานปกติ
- Reading จาก Hawkcast normalize แล้วเข้า pipeline เดียวกับ SailFish
  (`pipeline.ingest_athlete(...)`, คอลัมน์ `source="hawkcast"`) metadata
  (`matches`/`races`/`teams`/`devices`) upsert ผ่าน `LocalRepository` (Local PostgreSQL)
  เหมือน SailFish ไม่ใช่ Supabase

## Multi-source telemetry architecture (SailFish + HawkCast, 2026-08-14)

```text
             Source-specific ingest
                     │
        ┌────────────┴────────────┐
        │                         │
  SailFishClient            HawkCast Extension/Bridge
  (app/collector.py,        (app/hawkcast.py::_normalize)
   app/decoder.py)                │
        │                         │
        └────────────┬────────────┘
                      │
        Canonical telemetry reading dict
        (race_cd, team_cd, source, captured_at_ms,
         sog_knots, cog_degree, latitude, longitude)
                      │
          Common TelemetryPipeline (source-agnostic)
                      │
        ┌─────────────┴─────────────┐
        │                           │
  Local PostgreSQL            Firebase RTDB (live)
  (athlete_readings /               │
   telemetry_athlete_readings,      │
   raw_metadata carries             │
   source-specific extras)          │
        └─────────────┬─────────────┘
                      │
                  Frontend
```

Both sources share the same `matches`/`race_classes`/`races`/`teams`/`devices`
tables, the same `TelemetryPipeline`, the same Firebase RTDB `/live/{race_cd}`
shape, and the same public-visibility mechanism (`matches.is_public`,
`race_classes.public_live_enabled`/`public_history_enabled`,
`/publicRaces/{raceId}`) — there is no separate HawkCast copy of any of these.
IDs are namespaced (`hawkcast:{event_id}` / `hawkcast:{heat_id}` /
`hawkcast:device:{device_id}`) so they can never collide with SailFish IDs.

### Canonical fields (common to both sources)

| Field | Unit | Notes |
|---|---|---|
| `race_cd`, `team_cd`, `match_cd`, `level_cd`, `device_cd` | — | namespaced per source |
| `source` | `"sailfish"` \| `"hawkcast"` | |
| `captured_at_ms` | epoch ms UTC | |
| `sog_knots` | knots | HawkCast's `data.speed` is used as-is (see note below) |
| `cog_degree` | degrees [0,360) | HawkCast's `data.heading` used as-is |
| `latitude`, `longitude` | decimal degrees | |

**HawkCast speed unit**: the raw payload does not label a unit. Inferred (not
assumed) from two independent, internally-consistent signals in real captured
data: the GPS payload's `data.speed`/`speed_5s`/`speed_10s` and the separate
ranking payload's `sailor_speed` field land in the same numeric range for the
same athlete at the same time, and that range (0–17ish) matches plausible
dinghy/windsurfing knots, not km/h (÷1.852 would produce implausibly slow
values for a "fast" reading). No conversion is applied - `data.speed` is
treated as already being in knots, matching the pre-existing (unchanged)
mapping in `app/hawkcast.py`.

### Source-specific fields

| Concept | SailFish | HawkCast |
|---|---|---|
| Ranking/rank | not tracked as a live field | `athlete.rank`, published to `/live/{race_cd}/athletes/{team_cd}/rank` |
| Sail number / display name / nationality | from SailFish team roster | from HawkCast ranking broadcast (`sailor_number`/`sailor_name`), joined asynchronously - see below |
| `relative_signed_degree`, `relative_angle_degree`, `upwind_vmg_knots`, `vmc_knots` | computed during history import from archived wind+athlete readings (`app/history.py`) | **not computed for HawkCast** - HawkCast has no equivalent wind-instrument reading to compute these against; stays `null`, never fabricated |
| Raw source payload | `raw_metadata: {source: "sailfish"}` | `raw_metadata` carries `athlete_id`, `rank`, `rem_dist`, `lap`, etc. |

### HawkCast identity: device_id, not athlete_id

`team_cd` is `hawkcast:device:{device_id}` (the physical GPS tracker's ID),
**not** `hawkcast:{athlete_id}`. Verified against real captured production
data (2 real heats sampled): `device_id` is stable 1:1 with `athlete_id`
*within* a single heat (0 conflicts), and is only ever reassigned to a
different athlete *across* different heats (a shared rental GPS-tracker
fleet) - which `race_cd` already disambiguates. Canonical GPS/motion
telemetry (`data.lat/lon/speed/heading`) is accepted and recorded
**regardless of whether ranking/identity data has arrived yet** for that
device - ranking is a separate, asynchronously-arriving enrichment, not a
precondition for recording valid telemetry (see Troubleshooting below for
why this mattered).

### HawkCast lifecycle (waiting/live/finished)

**HawkCast exposes no explicit lifecycle state anywhere in its payload** —
verified by inspecting every real message type the bridge/extension observes
(`gps`, `ranking`, `event_snapshot`, `heat_discovered`, `connection`,
`event_poll`) in real captured production data: none carry a race/heat
status field, and `ranking[].status`/`ranking[].is_goal` were always
empty-string/false across the entire real sample. Packet silence is the only
observable signal.

`app/hawkcast_lifecycle.py::HawkcastLifecycleMonitor` implements a
**deliberate, documented timeout fallback**: a background sweep (every
`HAWKCAST_LIFECYCLE_POLL_SECONDS`, default 60s) marks any `hawkcast:*` race
whose most recent ingest (`races.updated_at`) is older than
`HAWKCAST_FINISH_TIMEOUT_SECONDS` (default 300s / 5 min) as
`sailfish_status="99"` (finished — reusing the same status column and value
every other query already filters on, not a new field, since no other
HawkCast-specific meaning was proven necessary). SailFish races are never
touched by this monitor (Python-side `race_cd.startswith("hawkcast:")`
check).

**Does not** set `archived_at`/`history_imported_at` — those specifically
mean "moved to the cold archive tables" (`athlete_readings`/
`wind_readings`), which is not where HawkCast telemetry lives (it stays in
`telemetry_athlete_readings`/`telemetry_wind_readings`, the same live-write
tables SailFish's live path uses). Practical effect: a finished HawkCast
race's track/replay remains reachable via the existing authenticated
`/api/races/{race_cd}/track`/`/replay` endpoints (which query
`telemetry_*` directly, unconditional on status), but does **not** yet
appear in the public catalog's "history" bucket
(`app/public.py::get_public_catalog` requires one of those two fields) —
a known, documented follow-up, not implemented this session.

### Tracker source isolation (fixed 2026-08-14)

`TrackerMonitor` (`app/tracker.py`) polls SailFish's own `get_snapshot` API
for pre-start GPS signal health — this only exists for SailFish races.
Because HawkCast races share the same `sailfish_status="50"` placeholder,
they used to get swept into this poll too, producing a caught-but-harmless
(never crashed, `RestartCount` never increased) but noisy
`ERROR:app.tracker:Tracker status poll failed for hawkcast:*` on every
cycle. Fixed by excluding any `race_cd` starting with `hawkcast:` from the
monitored set — HawkCast already gets its own live-signal data directly
from the bridge/extension and never needed this SailFish-specific path.

### Rank in the live athlete table

`rank` (HawkCast-only — SailFish has no equivalent live-rank concept) now
flows all the way through: `ranking[].rank` (HawkCast) → `_normalize()` →
`TelemetryPipeline` → Firebase RTDB (`/live/{race_cd}/athletes/{team_cd}/
rank`, already published from an earlier session) → `FirebaseLiveAthlete`/
`mapFirebaseAthlete` (frontend, `src/types/dashboard.ts`) → a new "อันดับ"
column in the live athlete table (`AthleteTable`,
`src/components/race-dashboard.tsx`). Stays `—` for SailFish athletes
(`rank` is `null`), never fabricated.

### Stale Firebase node cleanup (dry-run tool)

Nodes written under the pre-2026-08-14 identity scheme
(`hawkcast:{athleteId}`) stop updating once the fix ships (new writes go to
`hawkcast:device:{deviceId}`) but are **not deleted automatically** — RTDB
has no TTL/expiry mechanism, and deleting production data outright without
explicit confirmation is not something this session does unilaterally.

```bash
cd backend
python tools/hawkcast_stale_firebase_nodes.py                 # dry-run report only (default)
python tools/hawkcast_stale_firebase_nodes.py --stale-hours 12 # adjust threshold
python tools/hawkcast_stale_firebase_nodes.py --delete         # actually delete (operator decision)
```

A node is only ever classified deletable when it (1) does **not** start with
`device:` (old scheme), (2) has been inactive longer than `--stale-hours`
(default 6h — proves it's not currently updating), and (3) belongs to a
`hawkcast:*` race (never SailFish). Anything ambiguous (missing/unparseable
`updatedAt`) is reported as **uncertain** and never auto-deleted even with
`--delete`.

### Cloudflare ingress — investigated, NOT migrated this session

The operator's target architecture routes the Extension through a
Cloudflare Tunnel hostname instead of the bridge's current Tailscale IP
bind, so the extension needs no Tailscale membership. **This was
investigated but not implemented** — two `cloudflared` containers already
run on this host (`n8n_zort_cloudflared`, `notebooklm-tunnel`), but **both
run in token-based `tunnel run --token`/`TUNNEL_TOKEN` mode with no local
`config.yml`** — their ingress hostnames/rules live entirely in the
Cloudflare Zero Trust dashboard, not in any locally-inspectable file, and
reusing either without dashboard access risks silently breaking n8n's or
notebooklm's existing routing. No `~/.cloudflared/` or `/etc/cloudflared/`
config directory exists on this host either.

**Operator action required** (needs Cloudflare dashboard access this
session does not have):
1. In the Cloudflare Zero Trust dashboard, create a **new, dedicated**
   tunnel for HawkCast ingest (do not reuse the n8n_zort or notebooklm
   tunnels).
2. Add a public hostname route on that tunnel pointing to
   `http://127.0.0.1:8090` (the bridge — already bound there is fine to
   keep as a fallback, or move to `127.0.0.1`-only once Cloudflare is
   confirmed working, per the staged-cutover plan below).
3. Run the resulting `cloudflared` container/service on `ai-brain` (a
   `docker run cloudflare/cloudflared:latest tunnel run --token <new-token>`
   pattern, matching the existing containers, is the simplest way to keep
   it consistent with what's already running here).
4. Verify `curl https://<new-hostname>/api/hawkcast/status` returns the
   bridge's real status before changing the extension.
5. Only then update `external/hawkcast-extension/options.js`'s default/
   documented Bridge URL to the new HTTPS hostname, and switch the
   `hawkcast-bridge.service` unit's `--host` back to `127.0.0.1` (staged
   cutover — keep the Tailscale bind working until the Cloudflare path is
   verified end-to-end with real traffic, then remove it).

No extension or bridge-bind changes were made this session for this reason
— the currently-working Tailscale-based path (`--host <tailscale-ip>
--port 8090`) was left untouched rather than broken in pursuit of a
migration that can't be safely completed without dashboard access.

## การเชื่อมต่อและความปลอดภัย

### Supabase

- ใช้ PostgreSQL, Auth และ Realtime
- เปิด RLS ทุกตาราง
- `viewer` อ่าน normalized data ตามสิทธิ์
- `admin` ควบคุมระบบ ตั้งค่าการเผยแพร่ ตรวจ diagnostics และ export
- Backend ใช้ service-role key เพื่อเขียนข้อมูล
- Frontend ใช้เฉพาะ publishable/anon key
- หน้า Public ใช้ Security Definer RPC ที่คืนข้อมูลแบบตัดพิกัดและข้อมูลลับแล้ว

### Cloudflare Tunnel (production proxy path)

- Production frontend (Vercel) เรียก Backend ผ่าน **Cloudflare Tunnel**
  (`sailfish-cloudflared` sidecar ใน `backend/docker-compose.yml`):
  `Browser → Vercel → https://<hostname ที่ตั้งไว้ใน Cloudflare dashboard> → cloudflared → 127.0.0.1:8000 (uvicorn)`
  — เดิมเส้นทางนี้เป็น Tailscale Funnel มาก่อน ย้ายมา Cloudflare Tunnel แล้ว (การ
  map hostname → service อยู่ใน Cloudflare Zero Trust dashboard ไม่ใช่ในโค้ด)
- ตรวจสอบ ingress ปัจจุบันได้จาก log ของ container `sailfish_cloudflared`
  (`docker compose logs sailfish-cloudflared`) — จะเห็นบรรทัด "Updated to new
  configuration" พร้อม hostname → service ที่ตั้งไว้จริง
- Backend bind เฉพาะ `127.0.0.1:8000` — เข้าถึงจากนอกเครื่องได้ทางเดียวคือผ่าน Tunnel
  (`network_mode: host` ทำให้ `cloudflared` เห็น `localhost` เดียวกับที่ uvicorn ฟังอยู่)
- uvicorn รันด้วย `--proxy-headers` (ดู `backend/Dockerfile`) ซึ่งค่า default ของ
  `forwarded_allow_ips` คือ `127.0.0.1` เท่านั้น — trust `X-Forwarded-For` ก็ต่อเมื่อ
  connection ต้นทางมาจาก loopback (คือ `cloudflared` เอง) จึงไม่ได้เปิดให้ client
  ปลอมค่า header นี้ได้จากภายนอก
- **หมายเหตุ (สืบทอดจากยุค Tailscale Funnel)**: ตอนใช้ Tailscale Funnel เคยยืนยันแล้วว่า
  Funnel **ไม่ forward IP จริงของ browser ปลายทาง** มาให้ (ผู้ใช้หลายคนเห็นเป็น IP
  เดียวกัน) ทำให้ IP-based rate limiting ใช้แยกตัวตนผู้ใช้จริงไม่ได้ (ดูหัวข้อ Rate
  limiting ด้านล่าง) — ยังไม่ได้ตรวจซ้ำแบบ live ว่า Cloudflare Tunnel มีพฤติกรรม
  เดียวกันหรือเปล่า (โดยปกติ Cloudflare จะ forward IP จริงผ่าน `Cf-Connecting-Ip`/
  `X-Forwarded-For` ต่างจาก Funnel) โค้ด rate limiter เลยยังคง key แบบ global ไว้
  อย่างระมัดระวังจนกว่าจะยืนยันซ้ำ (ดู `backend/app/security.py`)
- `require_tailnet_source` (เคยบังคับ ARM/STOP/Override ต้องมาจาก CGNAT range
  `100.64.0.0/10`) **ถูกเอาออกจากโค้ดไปแล้วทั้งหมด** (ดู `test_tailnet_gate_is_fully_
  removed` ใน `backend/tests/test_security.py`) — ตอนนี้ทุก endpoint ควบคุมพึ่ง
  Firebase admin auth (`require_firebase_admin`) เป็นชั้นป้องกันเดียว ไม่มีการเช็ค
  แหล่งที่มาเครือข่ายแล้ว
- URL ของ Backend ถูกใส่ใน `NEXT_PUBLIC_CONTROL_API_URL`

### Rate limiting

- Rate limiter (`backend/app/security.py:SimpleRateLimiter`) เดิม key ด้วย
  `request.client.host` เพียงอย่างเดียว — เมื่อรวมกับพฤติกรรมของ Funnel ข้างต้น
  ทำให้ผู้ใช้ production **ทุกคนแชร์ bucket เดียวกัน** และโดน `429 Too Many Requests`
  แม้ใช้งาน dashboard ตามปกติ (root cause ของ regression ที่พบวันที่ 2026-08-13)
- แก้โดยเปลี่ยนไป key ด้วย **Firebase UID ที่ผ่านการ verify แล้ว** สำหรับทุก endpoint
  ที่ต้อง login (`Principal.user_id` จาก `require_firebase_user`/`_admin`/
  `require_race_access` — ไม่ใช่ header ที่ client ส่งมาเอง) ผ่าน
  `make_uid_rate_limit_dependency(...)` ซึ่งใช้ FastAPI dependency caching
  ต่อจาก auth dependency ที่ endpoint มีอยู่แล้ว จึงไม่ verify token ซ้ำสอง
- endpoint สาธารณะที่ไม่ login (`/public/*`) มี model แยกต่างหากทั้งหมด — ดูหัวข้อ
  "Rate limiting หน้าสาธารณะ (Public runtime)" ด้านล่าง เพราะ IP-based limiting
  ใช้ไม่ได้เลยกับ endpoint เหล่านี้ (ไม่มี Firebase UID ให้ key ด้วย และ Funnel ไม่
  forward IP จริงเหมือนกับ endpoint ที่ login แล้ว)
- ระดับ limit (ต่อ UID, sliding window 60 วินาที):
  - `authenticated_read_rate_limit` (120 req/min) — endpoint อ่านข้อมูล
    dashboard ทั้งหมด (`/api/races`, `/api/matches`, `/collectors`,
    `/history-imports`, track/replay/wind-track ฯลฯ) รองรับ initial load
    (4 request พร้อมกัน) และ polling หลายจุดพร้อมกันสบายๆ
  - `control_rate_limit` (60 req/min) — endpoint ที่มีผลข้างเคียง (sync,
    visibility, admin permissions/role, ARM/STOP/override, history retry)
  - `discover_rate_limit` (6 req/min) — เฉพาะ `/races/discover` เพราะยิง
    SailFish API จริงทุกครั้งที่เรียก ราคาแพงกว่า endpoint อื่นมาก

### Rate limiting หน้าสาธารณะ (Public runtime, 2026-08-14)

`/public/catalog`, `/public/race`, `/public/archive/athlete-history` ไม่มี
Firebase UID ให้ key ด้วยเลย (ผู้ใช้ไม่ต้อง login) — endpoint เหล่านี้เคยแชร์
`public_rate_limit` เดียวกัน (20 req/min, key ด้วย IP ที่เห็นจาก Funnel) ซึ่ง
พังจริงใน production: **Tailscale Funnel ทำให้ IP ต้นทางของผู้เข้าชมทุกคนไปรวม
กันเป็นค่าเดียว** (เหตุผลเดียวกับที่ endpoint ที่ login แล้วต้องเปลี่ยนไป key ด้วย
Firebase UID แทน) เท่ากับว่า limiter เดิมไม่ได้จำกัดต่อผู้เข้าชมเลย แต่จำกัด
traffic รวมของทั้งเว็บสาธารณะไว้ที่ 20 request/นาที — พิสูจน์แล้วจริงว่าแค่เปิด 3
tab พร้อมกัน (การใช้งานปกติทั่วไป) ก็ทำให้ 15 จาก 36 request โดน 429 (42%)

**ทางแก้ที่ถูกต้อง**: เมื่อไม่มี identity ที่เชื่อถือได้ต่อผู้เข้าชมในชั้นนี้ (และ
จะไม่ใช้ header ที่ client กำหนดเอง เช่น `X-Client-ID`/`X-User-ID` เป็น security
identity เด็ดขาด เพราะปลอมแปลง/หมุนใหม่ได้ตลอด) การป้องกันหลักจึงย้ายไปที่:

1. **Bounded query + caching** (`app/public.py`, `TTLCache`) — จุดป้องกันจริง
   ไม่ใช่ rate limiter: ผู้เข้าชมพร้อมกันหลายคนที่ Funnel รวม IP ให้เป็นค่าเดียว
   จะโดน cache ดูดซับ request ซ้ำแทนที่จะยิง Postgres ทุกครั้ง —
   `/public/catalog`/`/public/race` cache TTL ~5 วินาที (ข้อมูลเปลี่ยนช้า
   ยอมรับ staleness สั้นๆ ได้), `/public/archive/athlete-history` cache TTL
   5 นาที (ข้อมูล archive เปลี่ยนไม่ได้แล้วหลัง import เสร็จ — cache ยาวได้อย่าง
   ปลอดภัย) cache เก็บเฉพาะผลลัพธ์ที่ผ่าน visibility check แล้วเท่านั้น
   (รวมถึงผลลัพธ์ "ไม่เปิดเผย" แบบ negative cache) ไม่มีทางรั่วข้อมูลรอบส่วนตัว
2. **Rate limiter แบบ global-keyed อย่างตรงไปตรงมา** (`_global_key` ใน
   `app/security.py`) — ทุก request แชร์ bucket เดียวกันโดยตั้งใจ ไม่แสร้งทำเป็นว่า
   IP ที่ Funnel ส่งมาคือตัวแทนผู้เข้าชมแต่ละคน เป็นแค่ circuit breaker ชั้นสุดท้าย
   ไม่ใช่กลไกหลัก: `public_catalog_rate_limit`/`public_metadata_rate_limit`
   (600 req/min ทั้งคู่) และ `public_history_rate_limit` (300 req/min) — ตัวเลข
   มาจากการวัด traffic จริง (poll ทุก 5 วินาทีต่อ tab = ~12 req/min/tab) บวก
   margin ให้รองรับผู้เข้าชมพร้อมกันหลายสิบคนได้สบายๆ
3. **Bounded query parameters** ที่มีอยู่แล้วยังคงไว้ (`PUBLIC_ARCHIVE_ATHLETE_QUERY`):
   จำกัดสูงสุด 10,000 แถวต่อ request, `sample_seconds` ถูก clamp ทั้งใน FastAPI
   (`Query(ge=1, le=60)`) และซ้ำอีกชั้นใน SQL
4. **Firebase RTDB** สำหรับ live telemetry ยังใช้ Security Rules ป้องกันเหมือนเดิม
   ไม่ผ่าน rate limiter นี้เลย (ไม่ proxy live update ผ่าน FastAPI)

**ทดสอบจริงผ่าน production Funnel**: จำลอง 3 tab พร้อมกัน poll ทุก 5 วินาที
นาน 60 วินาที (เหมือนที่พิสูจน์ปัญหาเดิม) → **0/36 requests โดน 429**; ขยายเป็น
6 tab พร้อมกัน (catalog + poll + history) → **0/84 requests โดน 429**; burst
test 700 request รัวๆ ไปที่ `/public/catalog` → 594 ผ่าน, 106 โดน 429 ถูกต้อง
(พิสูจน์ว่า circuit breaker ยังทำงานอยู่จริงเมื่อเกิน 600/min)
- Frontend polling ที่มีอยู่แล้ว (`useVisibleInterval`, 3–10 วินาทีต่อจุด,
  pause เมื่อ tab ไม่ visible) ตรวจสอบแล้วว่าไม่มี retry-on-429 หรือ request
  storm — ทุก request ใน `loadWorkspaceData()` มี `.catch()` แยกต่อ request
  อยู่แล้ว และ `discoverMatches()` ทำงานเฉพาะตอนกดปุ่มเท่านั้น ไม่มี auto-fire
  จึงไม่ต้องแก้ฝั่ง frontend

### แก้ปัญหา HTTP 429 (Troubleshooting)

1. เช็คว่า error เกิดกับ endpoint กลุ่มไหน (read/control/discover/public) —
   แต่ละกลุ่มมี budget แยกกันตามหัวข้อ Rate limiting ด้านบน
2. ถ้าเป็นผู้ใช้คนเดียวโดนจริง (ไม่ใช่แชร์ bucket กับคนอื่น) แปลว่า client
   น่าจะยิง request ถี่ผิดปกติ (เช่น เปิดหลาย tab, effect loop) — ตรวจ Network
   tab ของ browser หรือ log ของ `useVisibleInterval` call site ที่เกี่ยวข้อง
3. `/races/discover` มี budget แคบสุด (6/min) เพราะยิง SailFish จริง — ปุ่ม
   Discover ไม่ควรถูกกดซ้ำถี่ๆ โดยตั้งใจ
4. เช็ค log backend (`docker logs sailfish_collector`) ว่ามี traceback หรือ
   `RestartCount` เพิ่มขึ้นหรือไม่ — ถ้ามีคือปัญหาอื่นนอกเหนือ rate limit
5. ห้ามแก้ปัญหาด้วยการปิด rate limiting ทั้งหมดหรือเพิ่ม limit แบบไม่จำกัด —
   ให้หาสาเหตุก่อนเสมอ (ดู root-cause ด้านบนเป็นตัวอย่าง)
6. **429 บนหน้าสาธารณะ (`/public/*`) โดยเฉพาะ**: อย่าคิดว่า IP ที่เห็นคือผู้เข้าชม
   จริงคนใดคนหนึ่ง — Funnel รวม IP ของทุกคนไว้เป็นค่าเดียวเสมอ 429 ที่เกิดขึ้นคือ
   traffic **รวม** ของทั้งเว็บสาธารณะเกิน budget (600/min สำหรับ
   catalog/metadata, 300/min สำหรับ history) ไม่ใช่ผู้เข้าชมคนใดคนหนึ่งเจาะจง —
   ถ้าเกิดขึ้นบ่อยระหว่างใช้งานปกติ ให้ตรวจ cache hit rate ก่อน (TTLCache ใน
   `app/public.py` ควรดูดซับ request ซ้ำเกือบทั้งหมดอยู่แล้ว) มากกว่าจะขยับ
   ตัวเลข limit ขึ้นตรงๆ

### Secrets

ห้าม commit:

- `.env` และ `.env.local`
- SailFish username/password/live token
- Supabase service-role key
- JWT secret
- token encryption key
- Authorization, Cookie หรือ session token

ปัจจุบัน SailFish access/refresh token อยู่ในหน่วยความจำของ process และยังไม่ได้เขียน
ลง disk ส่วน `TOKEN_ENCRYPTION_KEY` และ volume `sailfish_tokens` เตรียมไว้สำหรับ
การเก็บ token แบบเข้ารหัสในอนาคต แต่โค้ดปัจจุบันยังไม่ได้ใช้จริง ระบบไม่ log
request body หรือ Authorization header; explicit log-redaction middleware ยังเป็นงานที่ต้องเพิ่ม

## Backend API

ทุก endpoint ยกเว้น `/health` ต้องส่ง Supabase Bearer JWT ของผู้ใช้ role `admin`
และอุปกรณ์ต้องเชื่อม Tailscale

| Method | Endpoint | หน้าที่ |
|---|---|---|
| GET | `/health` | ตรวจว่า Backend ทำงาน (ไม่ต้อง auth) |
| GET | `/health/status` | สถานะ degraded mode: Supabase available/unavailable, Local PostgreSQL available, queue depth, dropped packet count, live-sync latency (ไม่ต้อง auth) |
| GET | `/api/races/{raceCd}/track` | ดึง track ของทุกทีมในรอบจาก Local PostgreSQL รองรับ `resolution` (`raw`/`1s`/`2s`/`5s`/`10s`), `from_ms`/`to_ms`, `max_points` |
| GET | `/api/races/{raceCd}/athletes/{teamCd}/track` | ดึง track ของนักกีฬาคนเดียว พารามิเตอร์เดียวกับด้านบน |
| GET | `/api/races/{raceCd}/replay` | Multi-team replay แบบ downsample (default `resolution=5s`) |
| GET | `/races/discover` | ค้นหาและบันทึกรายการแข่งขันทั้งหมดจาก SailFish โดยอ่านครบทุกหน้า |
| POST | `/races/sync` | Sync metadata ของทุกรอบโดยไม่เริ่ม Collector |
| GET | `/collectors` | ดู Collector ทั้งหมดในหน่วยความจำ |
| GET | `/collectors/{raceCd}` | ดู Collector ของรอบ |
| POST | `/collectors/{raceCd}/arm` | เตรียมเก็บข้อมูล |
| POST | `/collectors/{raceCd}/start-override` | เริ่มด้วยตนเองพร้อมเหตุผล |
| POST | `/collectors/{raceCd}/stop` | หยุดด้วยตนเองพร้อมเหตุผล |
| POST | `/collectors/{raceCd}/retry` | หยุดและเริ่ม Collector ใหม่ |
| GET | `/history-imports` | ดูงานนำเข้าประวัติ |
| GET | `/history-imports/{raceCd}` | ดูงานนำเข้าของรอบ |
| POST | `/history-imports/{raceCd}/retry` | นำเข้าประวัติทันที |
| POST | `/history-imports/batch` | นำเข้าหลายรอบตามคิว |
| POST | `/matches/{matchCd}/visibility` | เปิดหรือปิด Public ทั้งรายการ |
| POST | `/matches/{matchCd}/public-scope` | เปิดหรือปิด Public ทุกประเภทหรือเฉพาะประเภทตามตัวกรอง |
| POST | `/race-classes/{levelCd}/visibility` | API เดิมเพื่อ compatibility; UI ใหม่ไม่ใช้ |
| GET | `/diagnostics/{raceCd}` | ดูข้อมูลวินิจฉัย |

## Supabase migrations

ให้รันตามลำดับ:

1. `supabase/migrations/202607280001_initial_schema.sql`
   - ตารางหลัก, trigger, RLS และ policy
2. `supabase/migrations/202607280002_public_history.sql`
   - `history_imports` และ RPC สำหรับหน้าสาธารณะ/History
3. `supabase/migrations/202607290001_public_wind_history.sql`
   - RPC ตารางลมสาธารณะช่วงเวลาจริง/3/5/10 นาที
4. `supabase/migrations/202607290002_match_control_and_public.sql`
   - การเลือกเก็บรายรอบ, Public ระดับรายการ และกติกาหยุด Live หลัง Finish
5. `supabase/migrations/202607290003_contextual_public_visibility.sql`
   - เปิด Public ตามประเภทที่เลือก และใช้รอบที่จบเป็นสถานะรอรอบถัดไปโดยไม่ส่งข้อมูล Live
6. `supabase/migrations/202607290004_public_tracker_status.sql`
   - สถานะ Track/GPS ก่อนเริ่มแข่งและ RPC สาธารณะที่ไม่เปิดเผยพิกัด
7. `supabase/cleanup.sql`
   - pg_cron ลบ raw payload ที่หมดอายุ

Supabase ต้องเปิด extension `pg_cron` ก่อนรัน cleanup

## Environment variables

### Backend: `backend/.env`

เริ่มจาก `backend/.env.example`

| ตัวแปร | ใช้ทำอะไร |
|---|---|
| `ENVIRONMENT` | ชื่อ environment |
| `LOG_LEVEL` | ระดับ log |
| `CORS_ORIGINS` | Vercel production/preview domains ที่อนุญาต |
| `SUPABASE_URL` | URL ของ Supabase project |
| `SUPABASE_SERVICE_ROLE_KEY` | เขียนฐานข้อมูลและตรวจ role ใช้เฉพาะ Backend |
| `SUPABASE_JWT_SECRET` | ตรวจ Supabase JWT |
| `SAILFISH_BASE_URL` | URL หลักของ SailFish |
| `SAILFISH_TENANT_ID` | Tenant ของบัญชี SailFish |
| `SAILFISH_USERNAME` | ชื่อผู้ใช้ SailFish |
| `SAILFISH_PASSWORD` | รหัสผ่าน SailFish |
| `SAILFISH_LIVE_TOKEN` | token Live ชั่วคราวเมื่อค้นจาก response ไม่ได้ |
| `TOKEN_ENCRYPTION_KEY` | สำรองไว้สำหรับการเก็บ token แบบเข้ารหัส; โค้ดปัจจุบันยังไม่ใช้ |
| `RACE_STATUS_POLL_SECONDS` | รอบตรวจสถานะ SailFish |
| `HISTORY_IMPORT_DELAY_MINUTES` | ค่าเดิมเพื่อ compatibility; การนำเข้าใหม่รอคำสั่ง Admin |
| `HISTORY_IMPORT_RETRY_MINUTES` | เวลารอก่อนลอง import ใหม่ |
| `HISTORY_SCHEDULER_INTERVAL_SECONDS` | รอบทำงานของ scheduler |
| `RAW_RETENTION_DAYS` | จำนวนวันที่เก็บ raw payload ใน Supabase `raw_messages` (ใช้เฉพาะตอน `SUPABASE_RAW_MESSAGES_ENABLED=true`) |
| `WIND_FRESHNESS_SECONDS` | เวลาสูงสุดที่จับคู่ลมกับนักกีฬา |
| `ARCHIVE_DATABASE_URL` | Connection string ของ Local PostgreSQL (`sailfish_archive_postgres`) — ใช้ทั้งสำหรับ cold archive เดิมและ telemetry pipeline ใหม่ |
| `RAW_RUNTIME_CLEAR_AFTER_HOURS`, `ARCHIVE_AFTER_DAYS`, `ARCHIVE_SCHEDULER_INTERVAL_SECONDS` | ตั้งค่า `ArchiveManager` (cold-archive เดิม, ย้าย `athlete_readings`/`wind_readings` เก่าออกจาก Supabase) |
| `LOCAL_DATABASE_URL` | Connection string แยกสำหรับ telemetry pipeline ใหม่ (ว่าง = ใช้ค่าเดียวกับ `ARCHIVE_DATABASE_URL`) |
| `TELEMETRY_QUEUE_MAXSIZE` | ขนาดสูงสุดของ high-priority queue (default 20000) |
| `TELEMETRY_LOW_PRIORITY_QUEUE_MAXSIZE` | ขนาดสูงสุดของ low-priority (raw frame) queue (default 5000) |
| `TELEMETRY_BATCH_SIZE` | จำนวนแถวสูงสุดต่อ batch insert เข้า Local PostgreSQL (default 200) |
| `TELEMETRY_FLUSH_INTERVAL_MS` | เวลาสูงสุดก่อน flush batch แม้ยังไม่ถึงขนาด (default 150ms) |
| `LIVE_SYNC_INTERVAL_MS` | ความถี่ publish live state ไป Supabase (default 350ms) |
| `LOCAL_TELEMETRY_RETENTION_DAYS` | อายุสูงสุดของ `telemetry_athlete_readings`/`telemetry_wind_readings` (default 30 วัน) |
| `LOCAL_RAW_RETENTION_DAYS` | อายุสูงสุดของ `raw_frames` (default 14 วัน) |
| `SUPABASE_RAW_MESSAGES_ENABLED` | เปิด/ปิดการ mirror raw frame ไป Supabase `raw_messages` เพิ่มเติม (default `false`) |
| `SUPABASE_RETRY_MIN_SECONDS`, `SUPABASE_RETRY_MAX_SECONDS` | ช่วง exponential backoff สำหรับ retry เมื่อ Supabase ใช้งานไม่ได้ |
| `FIREBASE_PROJECT_ID` | Firebase project ID (`tracker-e732d`) — PUBLIC ค่านี้เอง แต่ backend ยังต้องมี credential แยก |
| `FIREBASE_DATABASE_URL` | URL ของ Realtime Database instance |
| `FIREBASE_CREDENTIALS_PATH` | **SECRET (path เท่านั้น)** path บน `ai-brain` ไปยัง service-account JSON — ห้าม commit ไฟล์นี้ |
| `GOOGLE_APPLICATION_CREDENTIALS` | ทางเลือกมาตรฐานแทน `FIREBASE_CREDENTIALS_PATH` — Admin SDK อ่านเองถ้า `FIREBASE_CREDENTIALS_PATH` ว่าง |
| `FIREBASE_LIVE_SYNC_INTERVAL_MS` | ความถี่ publish live state ไป Firebase RTDB (default 350ms) |
| `FIREBASE_RETRY_MIN_SECONDS`, `FIREBASE_RETRY_MAX_SECONDS` | ช่วง exponential backoff สำหรับ retry เมื่อ Firebase ใช้งานไม่ได้ |

### Frontend: Vercel หรือ `frontend/.env.local`

เริ่มจาก `frontend/.env.example`

| ตัวแปร | ใช้ทำอะไร |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | URL ของ Supabase |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | publishable/anon key สำหรับ Browser |
| `NEXT_PUBLIC_CONTROL_API_URL` | Cloudflare Tunnel HTTPS URL ของ `ai-brain` (เดิมเป็น Tailscale Serve URL) |
| `NEXT_PUBLIC_APP_NAME` | ชื่อแอป |
| `NEXT_PUBLIC_FIREBASE_API_KEY` | **PUBLIC** Firebase Web SDK config — ปลอดภัยที่จะ expose ใน browser bundle |
| `NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN` | **PUBLIC** `tracker-e732d.firebaseapp.com` |
| `NEXT_PUBLIC_FIREBASE_PROJECT_ID` | **PUBLIC** `tracker-e732d` |
| `NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET` | **PUBLIC** `tracker-e732d.firebasestorage.app` |
| `NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID` | **PUBLIC** `102964890397` |
| `NEXT_PUBLIC_FIREBASE_APP_ID` | **PUBLIC** `1:102964890397:web:f6f64a56c6dc0820d2eff4` |
| `NEXT_PUBLIC_FIREBASE_DATABASE_URL` | **PUBLIC** URL ของ Realtime Database instance |

ตัวแปรที่ขึ้นต้น `NEXT_PUBLIC_` ถูกส่งไป Browser ห้ามใส่ service-role key,
SailFish password, Firebase service-account JSON หรือ secret ใด ๆ — Firebase Web SDK
config (`apiKey` รวมอยู่ด้วย) เป็น public application config ตามมาตรฐานของ Firebase
เอง ไม่ใช่ secret (ตรวจสอบสิทธิ์จริงเกิดที่ Firebase Auth/RTDB security rules ไม่ใช่
การซ่อนค่านี้)

## ติดตั้ง Backend บน ai-brain

```bash
git clone https://github.com/kankrittapon/yrattracksf.git
cd yrattracksf/backend
cp .env.example .env
# ใส่ค่าจริงลง .env
docker compose up -d --build
docker compose ps
docker compose logs -f sailfish-collector
curl http://127.0.0.1:8000/health
```

ตั้ง Cloudflare Tunnel (แทน Tailscale Serve เดิม):

1. สร้าง Tunnel ใน Cloudflare Zero Trust dashboard, เพิ่ม Public Hostname route
   ชี้ไปที่ `http://localhost:8000` (ดู `backend/docker-compose.yml`'s
   `sailfish-cloudflared` service comment)
2. ใส่ connector token ที่ได้ลง `.env` เป็น `CLOUDFLARE_TUNNEL_TOKEN`
3. `docker compose up -d sailfish-cloudflared` (มากับ `docker compose up -d --build`
   ข้างบนอยู่แล้วถ้า service นี้อยู่ใน compose file)
4. ตรวจสอบด้วย `docker compose logs sailfish-cloudflared` (หา "Updated to new
   configuration") หรือ `curl https://<hostname ที่ตั้งไว้>/health`

Docker ใช้ `network_mode: host`, Uvicorn bind ที่ `127.0.0.1:8000`
และตั้ง `restart: unless-stopped` ส่วน Docker volume `sailfish_tokens`
ถูกประกาศเตรียมไว้ แต่โค้ดปัจจุบันยังไม่ได้เขียน token ลง volume

## การดูสถานะ/Log (Operational)

คำสั่งปลอดภัยสำหรับตรวจสถานะ ไม่ทำให้ service restart:

```bash
# Backend
docker compose -f backend/docker-compose.yml ps
docker logs --tail 100 sailfish_collector
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/health/status   # degraded-mode detail

# Hawkcast Bridge
systemctl status hawkcast-bridge --no-pager
journalctl -u hawkcast-bridge -f
```

### เมื่อ Supabase มีปัญหา (degraded/unavailable)

1. **อย่า** สั่ง `docker restart sailfish_collector` หรือ `systemctl restart hawkcast-bridge`
   ซ้ำ ๆ โดยหวังว่าจะแก้ปัญหา Supabase — Backend เวอร์ชันนี้ออกแบบให้เข้าสู่ degraded
   mode เองแล้วไม่ crash ตอน startup แม้ Supabase จะไม่พร้อมใช้งาน (ดู "Degraded mode"
   ด้านบน) การ restart ซ้ำไม่ช่วยและอาจทำให้เกิด restart loop เหมือนเหตุการณ์เดิม
2. ตรวจ `/health/status` ก่อนเสมอเพื่อดูว่า Backend เห็น Supabase อย่างไร, Local
   PostgreSQL พร้อมหรือไม่, queue depth และ dropped packet count เท่าไหร่
3. Telemetry ยังถูกเก็บเข้า Local PostgreSQL ต่อได้ตามปกติแม้ Supabase ล่มทั้งหมด —
   ไม่จำเป็นต้องหยุด Collector เพียงเพราะ Supabase มีปัญหา (แต่ถ้าตั้งใจหยุดไว้เพื่อเหตุผล
   อื่นอยู่แล้ว ให้คงสถานะหยุดไว้)
4. เมื่อ Supabase กลับมา ระบบ sync สถานะ active races และ live-state publish จะ retry
   เองแบบ backoff โดยไม่ต้องแทรกแซง

### ลำดับการเปิดระบบแบบควบคุม (Staged Production Startup)

**Stage 0 — Local Postgres:** `sailfish_archive_postgres` ต้อง `Up` ก่อนเสมอ
(`docker ps --filter name=sailfish_archive_postgres`)

**Stage 1 — Backend เท่านั้น, Hawkcast ปิด:**
```bash
cd backend && docker compose up -d --force-recreate sailfish-collector
```
สังเกตอย่างน้อย 15 นาที: `docker inspect sailfish_collector --format 'RestartCount: {{.RestartCount}}'`
ต้องเป็น 0 ตลอด, `/health/status` queue depth ต้องไม่ค่อย ๆ เพิ่มขึ้นเรื่อย ๆ,
`local_db.write_errors` ต้องเป็น 0 **หยุดทันทีถ้า** RestartCount เพิ่ม, queue depth
โตต่อเนื่อง, `local_db_write_p95_ms` > 250ms, `dropped_normalized_packets_total` > 0,
หรือ live delay ค้างเกิน 2 วินาทีต่อเนื่อง

**Stage 2 — เริ่มเก็บข้อมูล SailFish จริง** ภายใต้ load การแข่งขันจริง สังเกต
`/health/status` ต่อเนื่องระหว่างการแข่งขัน ตรวจ disk growth ของ
`sailfish_archive_postgres` เป็นระยะ

**Stage 3 — เปิด `hawkcast-bridge`** แยกต่างหากหลัง Stage 2 เสถียรแล้วเท่านั้น —
**ก่อนเปิดต้องแก้ `HAWKCAST_BRIDGE_TOKEN` ใน systemd unit ก่อน** (ดูหัวข้อ Hawkcast
Integration ด้านบนเรื่อง token ที่ไม่ได้ตั้งค่า) ไม่เช่นนั้น ingest endpoint ของ Bridge
จะไม่ตรวจสอบ token ผู้ส่งเลย

## ติดตั้ง Frontend บน Vercel

1. Import GitHub repository เข้า Vercel
2. ตั้ง Root Directory เป็น `frontend`
3. ใส่ Frontend environment variables
4. Deploy
5. หลังจากนั้นทุก commit ที่ push เข้า `main` จะ deploy อัตโนมัติ

พัฒนาในเครื่อง:

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

## ทดสอบ

Frontend:

```powershell
cd frontend
npm run typecheck
npm run build
```

Backend:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[test]"
pytest -q
```

## งานที่ยังต้องตรวจเมื่อ SailFish เปลี่ยน protocol

- ยืนยัน field mapping ของ binary `SAIL_DATA_P` และ `BUOY_DATA` ด้วย fixture จริง
- เทียบทิศลมบนหน้า SailFish ว่าเป็นทิศ “ลมพัดมาจาก” อย่างสม่ำเสมอ
- ตรวจ Start/Finish จาก `RACE_CONTROL` หาก SailFish เปลี่ยนค่า status
- ตรวจวิธี refresh Live token อัตโนมัติเมื่อ token หมดอายุ

หากข้อมูลหายหรือ decoder ไม่รู้จัก payload ให้ใช้
`sailfish-inspector-extension/` จับ log ใหม่ แล้วเพิ่ม fixture/test ก่อนแก้ decoder

## Firebase Manual Setup Required (Operator Steps)

สิ่งที่ต้องทำเองใน Firebase Console — **ยังไม่มีขั้นตอนใดทำอัตโนมัติในโค้ด**:

1. เปิด Authentication provider ที่ต้องการ (Email/Password อย่างน้อย — ตรงกับที่
   `frontend/src/app/login/page.tsx` ใช้อยู่ตอนนี้)
2. สร้าง/เปิดใช้ Realtime Database (เลือก region ให้เหมาะสม — ใกล้ ai-brain/ผู้ใช้งานหลัก)
3. Deploy `firebase/database.rules.json` (`firebase deploy --only database` จาก
   `firebase/` หลังติดตั้ง `firebase-tools` และ `firebase login`)
4. สร้าง Service Account / Admin SDK credential (Project Settings → Service Accounts →
   Generate new private key) — **ห้าม commit ไฟล์ JSON นี้เข้า git เด็ดขาด**
5. วางไฟล์ credential ไว้บน `ai-brain` ในตำแหน่งปลอดภัย (เช่น `/secure/path/` นอก
   repository, permission จำกัดเฉพาะ user ที่รัน backend)
6. ตั้ง `FIREBASE_CREDENTIALS_PATH` (หรือ `GOOGLE_APPLICATION_CREDENTIALS`) ใน
   `backend/.env` ให้ชี้ไปที่ไฟล์นั้น พร้อม `FIREBASE_PROJECT_ID`, `FIREBASE_DATABASE_URL`
7. เพิ่ม Frontend public config (`NEXT_PUBLIC_FIREBASE_*`) ใน Vercel environment
   variables — ค่าพวกนี้เป็น public config ปลอดภัยที่จะ expose ในบราวเซอร์
8. สำหรับผู้ใช้แต่ละคน: สร้าง Firebase Auth user (อีเมล/รหัสผ่านเดียวกับที่ใช้ใน
   Supabase — จำเป็นเพราะหน้า login ปัจจุบัน sign-in ทั้งสองระบบพร้อมกัน ดู
   "สถาปัตยกรรม Firebase" ด้านบน) และตั้ง custom claim/token field `role` และโหนด
   `racePermissions/{uid}/{raceId}` สำหรับ coach ที่ต้องเข้าถึงเฉพาะบางรอบ — **ยังไม่มี
   เครื่องมือ/หน้า Admin สำหรับตั้งค่าพวกนี้ในโค้ดตอนนี้** ต้องทำผ่าน Firebase Console/
   Admin SDK script เอง

ห้ามเปิดเผย service-account JSON ที่ไหนก็ตาม รวมถึงห้ามส่งให้ Coach/ผู้ใช้ทั่วไปเด็ดขาด —
เฉพาะ backend บน `ai-brain` เท่านั้นที่ควรถือไฟล์นี้

## Supabase Dependency Audit

อัปเดตหลัง session "FINAL CLOSEOUT" — ตรวจสอบจากซอร์สโค้ดจริง และยืนยันด้วยการรัน
container จริง (ไม่ใช่การประเมินเชิงทฤษฎี):

### CRITICAL = 0 ✅

ทั้งสามจุดจาก audit รอบก่อนแก้หมดแล้ว session นี้:

- ✅ **Login/route protection** — Firebase Auth เป็น sole authoritative session แล้ว
  (`src/proxy.ts` เช็คว่ามี cookie `yrat_session`, `(dashboard)/layout.tsx` ยืนยันจริงกับ
  backend `GET /api/auth/me`) ไม่มี Supabase session fallback อีกต่อไป — dual sign-in
  ถูกลบออกแล้ว ดู "Login / Session" ด้านล่างสำหรับ flow เต็ม และข้อจำกัดที่ยังไม่ได้
  ทดสอบผ่าน browser จริง
- ✅ **Role ของผู้ใช้** — มาจาก `GET /api/auth/me` (Firebase, RTDB `users/{uid}/role`)
  ทั้งหมดแล้ว ไม่ query Supabase `profiles` อีกต่อไป
- ✅ **กราฟแนวโน้มลม** — ย้ายไป `GET /api/races/{race_cd}/wind-track` (Local
  PostgreSQL, `local_db.fetch_wind_track`) แล้ว, ทดสอบ field fidelity จริง

### แก้ไขแล้วใน session นี้ (ย้ายจาก CRITICAL เดิม)

- ✅ **รายการรอบ/ทีม/รายการแข่งขันในหน้า Dashboard** — ย้ายไป
  `GET /api/matches`, `/api/races`, `/api/races/{race_cd}/teams`,
  `/api/races/{race_cd}/devices` (Local PostgreSQL, Firebase-authed, coach เห็นเฉพาะ
  รอบที่ได้รับอนุญาตผ่าน RTDB `racePermissions`) ทดสอบจริงกับ local Postgres แล้ว
- ✅ **Admin control panel** (`/races/discover`, `/races/sync`, `/collectors/*`,
  `/history-imports/*`, visibility endpoints) — ย้ายจาก Supabase `require_admin` ไป
  `require_firebase_admin` ทั้งหมด, frontend `adminRequest()` ส่ง Firebase ID token แล้ว
- ✅ **Metadata bootstrap writes** จาก `collector.py`/`hawkcast.py`/`tracker.py`/
  `history.py` — เขียนไป `app/local_metadata.py` (Local PostgreSQL) เป็นหลักแล้ว
  ทั้งหมด รอบ/ทีมใหม่ลงทะเบียนได้ปกติแม้ Supabase ล่มสนิท
- ✅ **Startup bootstrap / auto-resume** — อ่าน active races จาก Local PostgreSQL แทน
  Supabase แล้ว (`_bootstrap_active_collectors`), ตัดปัญหาเดิมที่ Supabase กลับมาแล้ว
  อาจ auto-arm รอบเก่าที่ไม่มีใครตรวจสอบ
- ✅ **TrackerMonitor / HistoryImportManager** — อ่าน/เขียน Local PostgreSQL ทั้งหมด
  ไม่ poll Supabase อีกต่อไป — ยืนยันแล้วบน container จริง: **ไม่มี Supabase 503
  traceback แม้แต่บรรทัดเดียว** ตลอดช่วงที่สังเกต (ก่อนหน้านี้ spam ทุกไม่กี่วินาที)

### NON-CRITICAL

- `collector_status`, `data_quality_events` realtime subscription บนหน้า Dashboard —
  ยังใช้ Supabase Realtime (คนละ concern จาก athlete/wind live state ที่ย้ายไป Firebase
  แล้ว) เสื่อมสภาพได้ถ้า Supabase ล่ม แต่ไม่บล็อกการดู race/live/history หลัก — ควรย้ายไป
  local `/collectors/{race_cd}` polling หรือ Firebase ในรอบถัดไป
- `audit_logs` insert ตอน export CSV (frontend, บรรทัดสุดท้ายของ `exportCsv`) — cosmetic
  logging ไปยัง Supabase `audit_logs` แยกจาก backend's local `audit_logs` (ผ่าน
  `LocalRepository.audit`) ซึ่งใช้บันทึก admin action ฝั่ง backend แล้ว
- `/archive/athlete-history` endpoint — ใช้ `races.archived_at` จาก **Local
  PostgreSQL** แล้ว (ไม่ใช่ Supabase อีกต่อไป — แก้ระหว่างทางของ session นี้)

### LEGACY (ปิดโดย default, ไม่ block อะไร)

- Supabase `athlete_readings`/`wind_readings` — cold-archive source ของ
  `ArchiveManager` เดิม **ปิดโดย default** (`SUPABASE_LEGACY_ARCHIVE_ENABLED=false`)
  ไม่ poll Supabase เลยจนกว่าจะเปิดใช้เอง
- Supabase `live_athlete_state`/`live_wind_state` + migration `202608130001` — เขียน
  ไม่ถึงอีกต่อไป (Firebase RTDB แทนแล้ว) ตารางยังอยู่เฉยๆ ปลอดภัยที่จะทิ้งไว้
- Supabase `raw_messages` — compat mirror ปิดโดย default
  (`SUPABASE_RAW_MESSAGES_ENABLED=false`)
- Supabase `profiles` table — ยังใช้อยู่เพื่อ role lookup คู่กับ session gate ที่ยังไม่ย้าย
  (ดู CRITICAL ด้านบน)

**สรุป: CRITICAL = 0** — login/session, race/team selection, admin control,
telemetry/history/replay/CSV, live state, และ wind trend ทำงานได้จริงทั้งหมดโดยไม่ต้อง
พึ่ง Supabase SQL แล้ว ยืนยันด้วย container จริงที่ log สะอาดสนิท (`RestartCount: 0`,
ไม่มี Supabase traceback แม้แต่บรรทัดเดียว) และ regression test 15/15 ผ่าน
(`tools/race_lifecycle_regression_test.py`) **ข้อจำกัดเดียวที่เหลือ:** browser-level
end-to-end ของ login flow ยังไม่ได้ทดสอบจริง (ไม่มีบัญชีทดสอบในเซสชันนี้) — verified
เฉพาะระดับ backend HTTP + code review เท่านั้น ดู "Login / Session" ด้านล่าง

## Login / Session (Firebase Auth, authoritative)

```
Firebase client sign-in (email/password)
    ↓ getIdToken()
POST /api/session (Next.js Route Handler, frontend's own domain)
    ↓ ส่ง idToken ไปให้ backend
POST /api/auth/session (backend, reached via Cloudflare Tunnel domain)
    ↓ verify_id_token + create_session_cookie (Firebase Admin SDK)
    ↓ คืนค่า sessionCookie string กลับมา (JSON body, ไม่ใช่ Set-Cookie จาก backend เอง)
Next.js Route Handler ตั้ง cookie `yrat_session` เป็น first-party httpOnly cookie
    (บน domain ของ Vercel เอง — ไม่ใช่ cross-site cookie เพราะ backend ไม่เคยตั้ง cookie เอง)
    ↓
proxy.ts (middleware, Edge runtime) เช็คแค่ "cookie มีอยู่ไหม" — fast heuristic เท่านั้น
    ↓
(dashboard)/layout.tsx (Server Component, Node.js runtime) เรียก
GET /api/auth/me พร้อม cookie value เป็น Bearer token — backend verify
ผ่าน Admin SDK จริง (เช็ค revocation ด้วย) — **นี่คือจุดตรวจสอบที่เชื่อถือได้จริง**
```

Logout: `DELETE /api/session` → เรียก backend `DELETE /api/auth/session` (revoke
refresh tokens ทั้งหมดของ user — หมายเหตุ: logout จาก device อื่นด้วย ไม่ใช่แค่ device
ปัจจุบัน เพราะไม่มี per-session tracking) → clear cookie ฝั่ง frontend เสมอไม่ว่า backend
call จะสำเร็จหรือไม่

**ยังไม่ได้ทดสอบผ่าน browser จริง** — ไม่มีบัญชีทดสอบให้ login จริงในเซสชันนี้ Manual test
checklist สำหรับก่อน production:

1. เปิดหน้า `/login`, กรอกอีเมล/รหัสผ่าน Firebase, submit
2. ยืนยัน redirect ไป `/overview` สำเร็จ
3. เปิด DevTools → Application → Cookies → ยืนยันมี `yrat_session` (httpOnly, Secure)
4. Refresh หน้า → ยืนยันยัง login อยู่ (ไม่เด้งกลับ `/login`)
5. เปิด tab ใหม่ไปตรง `/control` (ถ้า role=coach) → ยืนยันถูก reject/UI ซ่อนปุ่ม admin
6. กด logout → ยืนยัน cookie หายและ redirect ไป `/login`
7. พยายามเข้า `/overview` หลัง logout → ยืนยันเด้งกลับ `/login`

## Networking (LAN / Tailscale / Cloudflare Tunnel / internal localhost)

ตรวจสอบจริงจาก `ai-brain` (2026-09-16, หลังย้าย ingress จาก Tailscale Funnel มา
Cloudflare Tunnel):

- **LAN:** `192.168.1.248` (interface `enp5s0`)
- **Tailscale:** `100.68.88.63` (`ai-brain`) — ยังรันอยู่และใช้งานจริงบนเครื่องนี้
  (SSH/remote access ของ `ai-brain` เอง และ service อื่นที่ไม่เกี่ยวกับโปรเจกต์นี้ เช่น
  `hermes-research` บนพอร์ต 8100) **แต่ไม่ได้ proxy backend ของโปรเจกต์นี้ (พอร์ต 8000)
  อีกต่อไปแล้ว** — ยืนยันแล้วด้วย `tailscale serve status`/`tailscale funnel status`
  ว่าไม่มีรายการ proxy ไปพอร์ต 8000 เหลืออยู่เลย ห้ามลบ/ปิด tailscaled บนเครื่องนี้
  เพราะจะตัดการเข้าถึงระยะไกลของเครื่องทั้งหมด ไม่ใช่แค่ตัวที่เกี่ยวกับโปรเจกต์นี้
- **Cloudflare Tunnel (ingress ปัจจุบันของ backend):** container `sailfish_cloudflared`
  (`backend/docker-compose.yml`, `network_mode: host`) เชื่อมต่อขาออกไป Cloudflare แล้ว
  proxy กลับเข้ามาที่ `http://127.0.0.1:8000` — hostname/ingress rule ตั้งอยู่ใน
  Cloudflare Zero Trust dashboard (ไม่ใช่ในโค้ด) เช็คได้จาก
  `docker compose logs sailfish-cloudflared` (บรรทัด "Updated to new configuration")
  — Backend เองยัง bind แค่ `127.0.0.1:8000` เหมือนเดิม (ตรวจสอบจริงด้วย `ss -lntp`)
  ไม่เปิด `0.0.0.0` ตรงๆ, Cloudflare จัดการ TLS termination + proxy ให้
- **internal localhost:** backend `127.0.0.1:8000`, local Postgres `127.0.0.1:5433`
  — ใช้เฉพาะภายใน container/host เดียวกัน ไม่ได้ expose ตรงออกไป

`NEXT_PUBLIC_CONTROL_API_URL` (frontend) ควรชี้ไปที่ hostname ของ Cloudflare Tunnel
(ตัวอย่างที่ตั้งไว้จริง: `https://sfyrat.kankrittapon.online`) ไม่ใช่ Tailscale URL แบบเดิม

## Backup / Restore (Local PostgreSQL)

**ยังไม่มี automated backup ตั้งไว้** — เอกสารนี้ระบุ procedure พื้นฐานเท่านั้น
(ไม่ได้ implement/schedule อะไรใน session นี้):

```bash
# Backup (metadata + telemetry รวมกัน, ไฟล์เดียว)
docker exec sailfish_archive_postgres pg_dump -U sailfish_archive sailfish_archive \
  | gzip > sailfish_archive_$(date +%Y%m%d_%H%M%S).sql.gz

# Restore (ระวัง: จะเขียนทับข้อมูลที่มีอยู่)
gunzip -c sailfish_archive_YYYYMMDD_HHMMSS.sql.gz \
  | docker exec -i sailfish_archive_postgres psql -U sailfish_archive -d sailfish_archive
```

Retention ปัจจุบัน (env vars, `backend/.env.example`): `LOCAL_TELEMETRY_RETENTION_DAYS`
(default 30), `LOCAL_RAW_RETENTION_DAYS` (default 14) — purge ทำงานอัตโนมัติทุก 1
ชั่วโมงผ่าน `TelemetryPipeline._retention_loop` metadata table (`matches`/`races`/
`teams`/ฯลฯ) **ไม่มี retention policy** — เก็บถาวรจนกว่าจะลบเอง

## แผนในอนาคต (PLANNED — ยังไม่ได้ implement)

รายละเอียดเพิ่มเติมอยู่ใน `planned.md` และ `COACH-OFFLINE-PACKAGE-DESIGN-PLANNED.md`

- **Coach History / Offline Race Package** — แนวคิดเบื้องต้น: export ประวัติรอบที่จบแล้ว
  จาก Local PostgreSQL เป็นแพ็กเกจ, โค้ชได้รับ scoped credential/key ที่จำกัดสิทธิ์เฉพาะ
  รอบที่ได้รับอนุญาต, ดาวน์โหลดแล้ว import เข้า browser local storage/IndexedDB/OPFS
  เพื่อดู replay โดยไม่ต้องพึ่งการเก็บ telemetry นับล้านแถวใน Supabase — **ยังไม่มีโค้ด
  ส่วนนี้ในระบบ**, เป็นทิศทางที่วางไว้เท่านั้น ดู design doc
  `COACH-OFFLINE-PACKAGE-DESIGN-PLANNED.md` สำหรับ package format, exporter API
  และ coach credential model ที่ร่างไว้ (ยังไม่ implement)
- Supabase capacity/resource cleanup หลังเหตุการณ์ resource exhaustion — ยังไม่เสร็จ
  ต้องทำก่อนจะกลับมาเปิด `sailfish_collector` และ `hawkcast-bridge` แบบถาวร

Production
