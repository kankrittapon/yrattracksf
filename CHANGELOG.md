# บันทึกการเปลี่ยนแปลง

เอกสารนี้สรุปการเปลี่ยนแปลงสำคัญของระบบ SailFish Race Intelligence

## 2026-12-11 — แก้ index ของ VMC ใน runtime

### แก้ไข: `vmc_knots` อ่านผิด field (`runtime[27]` = SOG สูงสุด ไม่ใช่ VMC)

- `app/decoder.py::normalize_team` เปลี่ยนจาก `runtime[27]` เป็น `runtime[30]`
- หลักฐาน: โค้ดหน้า track ของ SailFish (`appX.min.js`) map `[27] → maxSog`, `[30] → vmc`, `[40] → vmg`
  และข้อมูลที่เก็บไว้ใน local DB 124,376 แถว: ค่า index 27 **ไม่เคยลดลง** ภายในรอบเดียวกัน
  (0 ครั้ง), ไม่เคยติดลบ และ ≥ SOG 99.96% — คือ max SOG สะสม ไม่ใช่ VMC
  (การ "ยืนยัน" เมื่อ 2026-07-30 น่าจะเทียบกับคอลัมน์ Max.SOG ที่อยู่ติดกัน)
- ข้อมูลเก่าที่บันทึกไปแล้ว `vmc_knots` ยังเป็นค่า max SOG อยู่ (ไม่มี raw runtime เหลือให้ backfill ค่าที่ถูกต้อง)

## 2026-08-14 (ต่อ x4) — HawkCast production closeout

### แก้ไข: TrackerMonitor poll HawkCast race ผ่าน SailFish API (log noise)

- `app/tracker.py::poll_once` กรอง race_cd ที่ขึ้นต้นด้วย `hawkcast:` ออกจาก
  รายการที่ poll ผ่าน SailFish `get_snapshot` — เดิม error ถูก catch ไว้แล้ว
  (ไม่ crash, `RestartCount` ไม่เพิ่ม) แต่ spam log ทุก cycle
- ยืนยันจริงกับ production traffic: 0 occurrence ของ
  `Tracker status poll failed for hawkcast:*` หลังแก้ (เทียบกับก่อนแก้ที่เกิด
  ต่อเนื่อง)

### เพิ่ม: HawkCast lifecycle (waiting/live/finished) ผ่าน silence timeout

- ตรวจสอบ real captured data ครบทุก message type ที่ HawkCast ส่งมา (`gps`,
  `ranking`, `event_snapshot`, `heat_discovered`, `connection`,
  `event_poll`) — **ไม่มี field ระบุ lifecycle state ที่ชัดเจนเลย**
  (`ranking[].status`/`is_goal` เป็นค่าว่าง/false เสมอในข้อมูลจริง) —
  packet silence เป็นสัญญาณเดียวที่สังเกตได้จริง
- เพิ่ม `app/hawkcast_lifecycle.py::HawkcastLifecycleMonitor` — background
  sweep (ทุก 60s) เปลี่ยน `sailfish_status` เป็น `"99"` ให้ race `hawkcast:*`
  ที่ไม่มี ingest มา >5 นาที (ค่า default ทั้งคู่ตั้งได้ผ่าน config) —
  **ตั้งใจไม่ตั้ง** `archived_at`/`history_imported_at` เพราะ field นี้แปลว่า
  "ย้ายไปตาราง cold archive แล้ว" ซึ่ง HawkCast telemetry ไม่ได้อยู่ที่นั่น
  (อยู่ใน `telemetry_athlete_readings` เหมือน SailFish live path) — track/replay
  endpoint ที่มีอยู่แล้วยังใช้งานได้ปกติ แต่ยังไม่ขึ้นในหมวด public-history
  catalog (ต้องมี field นี้) — เป็น follow-up ที่บันทึกไว้ ยังไม่ทำรอบนี้

### เพิ่ม: Rank ในตารางนักกีฬาสด (frontend)

- `rank` (HawkCast-only) ไหลจาก payload จริง → `_normalize()` → pipeline →
  Firebase RTDB → `mapFirebaseAthlete` → column "อันดับ" ใหม่ใน
  `AthleteTable` — เป็น `—` เสมอสำหรับ SailFish (ไม่ fabricate)

### เพิ่ม: เครื่องมือ dry-run ล้าง Firebase node เก่า (ยังไม่รันจริง)

- `backend/tools/hawkcast_stale_firebase_nodes.py` — dry-run โดย default
  ตรวจ node เก่า scheme `hawkcast:{athleteId}` ที่ไม่ได้ update มานานเกิน
  threshold (default 6 ชม.) เฉพาะ race `hawkcast:*` เท่านั้น ไม่แตะ SailFish
  เด็ดขาด — รันจริงกับ production dry-run แล้ว พบ node เก่า 58 ตัว (threshold
  ทดสอบ 0.1 ชม.) แต่ **ยังไม่ได้ลบจริง** (`--delete` ต้อง operator สั่งเอง)

### ตรวจสอบแล้วแต่ยังไม่ implement: Cloudflare ingress สำหรับ Extension

- พบ cloudflared container ที่รันอยู่แล้ว 2 ตัว (`n8n_zort_cloudflared`,
  `notebooklm-tunnel`) แต่ทั้งคู่รันแบบ `tunnel run --token` (ingress config
  อยู่บน Cloudflare dashboard ทั้งหมด ไม่มีไฟล์ local ให้ตรวจ) — reuse โดยไม่มี
  สิทธิ์เข้า dashboard เสี่ยงทำ route ของ n8n/notebooklm พังโดยไม่รู้ตัว —
  **ต้องให้ operator สร้าง tunnel ใหม่แยกต่างหากสำหรับ HawkCast** (ขั้นตอนละเอียด
  อยู่ใน README "Cloudflare ingress") — Extension/Bridge bind ไม่ได้แก้อะไรใน
  session นี้ เพื่อไม่ให้ path ที่ทำงานอยู่ตอนนี้ (Tailscale) พัง
- **เหตุการณ์ระหว่างตรวจสอบ (แก้ไขแล้ว)**: คำสั่ง `docker inspect` ที่ใช้ตรวจ
  container ของ n8n_zort_cloudflared พิมพ์ tunnel run-token จริงออกทาง
  terminal โดยไม่ตั้งใจ (ไม่ใช่ config ของ YRAT) — ไม่ได้ใช้ค่านั้นทำอะไรต่อ
  แต่แนะนำให้ operator rotate token นั้นผ่าน Cloudflare dashboard เพื่อความ
  ปลอดภัย

### Vendored: `external/hawkcast-extension/` เข้า git repo

- ตรวจสอบแล้วว่าไม่มี `.git` แยก, ไม่มี secret, ไม่มี `node_modules`/build
  artifact — vendor เข้า repo นี้ตามที่ operator ระบุไว้ว่าเป็นทางเลือกที่
  ต้องการเมื่อเงื่อนไขเหล่านี้ผ่าน (extension เป็น production-critical
  component จริงแล้ว มีข้อมูลการแข่งขันจริงไหลผ่าน)

### Tests

- เพิ่ม 3 tests (TrackerMonitor แยก HawkCast/SailFish ถูกต้อง), 4 tests
  (HawkcastLifecycleMonitor), 5 tests (stale-node classification logic) —
  รวม baseline 161 → **173 tests ผ่านทั้งหมด**

## 2026-08-14 (ต่อ x3)

### แก้ไข: HawkCast แสดง Speed/COG เป็น "—" แม้ต้นทางมีค่าจริง

- Root cause (ยืนยันด้วยข้อมูลจริงจาก production, ไม่ใช่การเดา): 
  `backend/app/hawkcast.py::_normalize` เดิมบังคับให้ GPS reading ทุกแถวต้องมี
  ranking-joined `athlete` object ก่อนถึงจะ accept — วัดกับ real captured
  telemetry จริง 109,502 GPS packets พบว่า **22.5% (24,693 แถว) ถูก drop ทิ้งทั้งแถว**
  รวมถึงค่า speed/heading ที่ถูกต้องอยู่แล้วด้วย เพราะ ranking broadcast ของ device
  นั้นยังมาไม่ถึง ณ เวลานั้น — แถวที่ accept ได้มี sog_knots/cog_degree ถูกต้อง 100%
  เสมอ (0 null ในทุกแถวที่ accept) พิสูจน์ว่าไม่ใช่ปัญหา field-mapping/unit
- แก้โดยแยก canonical telemetry (lat/lon/speed/heading/เวลา) ออกจาก identity
  enrichment (rank/sail_no/ชื่อ) — telemetry ไม่ต้องรอ ranking join อีกต่อไป
- เปลี่ยน team identity จาก `hawkcast:{athlete_id}` เป็น `hawkcast:device:{device_id}`
  — ยืนยันด้วยข้อมูลจริงว่า `device_id` เสถียร 1:1 กับ `athlete_id` **ภายใน heat
  เดียวกัน** เสมอ (0 conflict ใน 2 heat ที่ตรวจ) ถูก reuse ข้าม heat เท่านั้น (fleet
  GPS tracker ใช้ร่วมกันข้ามรอบ) ซึ่ง `race_cd` (namespaced ด้วย heat_id) แยกให้แล้ว
  โดยธรรมชาติ
- ป้องกัน identity ถูก null ทับ: batch ที่ไม่มี ranking join จะไม่เขียนทับ
  team_name/sail_no/nationality ที่รู้อยู่แล้วจาก batch ก่อนหน้า
- ยืนยันผลจริงหลังแก้: replay ข้อมูล production เดิม 115,871 GPS packets → **0 แถว
  ถูก drop** (จาก 22.5% เดิม), sog_knots/cog_degree ยัง 100% ถูกต้องเหมือนเดิม
- ทดสอบกับ HawkCast production traffic จริงที่กำลังวิ่งอยู่ (ไม่ได้แตะต้อง/แทรกแซง
  การแข่งขันจริง เป็นการสังเกตอย่างเดียว): `packets_total` เพิ่มต่อเนื่อง,
  `dropped_raw_packets_total`/`dropped_normalized_packets_total`/`write_errors`/
  `firebase_errors_total` = 0 ทั้งหมด, local DB write latency ~6.8ms, Firebase sync
  latency ~55.5ms (ต่ำกว่าเป้า p95<250ms/live delay<2s มาก) ตรวจ Firebase RTDB จริง
  พบ athlete node ใหม่ที่ key ด้วย `hawkcast:device:{deviceId}` มี speed/heading/rank
  ครบถ้วนถูกต้อง
- ไม่มี schema migration — ใช้ตาราง/คอลัมน์เดิมทั้งหมด (`teams`, `devices`,
  `telemetry_athlete_readings` ฯลฯ) เปลี่ยนแค่ logic การ normalize และ scheme ของ
  `team_cd`
- SailFish normalization path ไม่ถูกแตะต้องเลย (คนละไฟล์/ฟังก์ชัน — `app/hawkcast.py`
  เท่านั้นที่แก้)
- **พบแต่ไม่แก้ (นอกขอบเขตงานนี้)**: `app/tracker.py` (`TrackerMonitor`) พยายาม poll
  SailFish `get_snapshot` ให้กับ HawkCast race_cd ด้วย (เช่น `hawkcast:2954`) ทำให้เกิด
  `ERROR:app.tracker:Tracker status poll failed` วนซ้ำใน log — exception ถูก catch
  ไว้แล้ว ไม่กระทบข้อมูล/ไม่ทำให้ container restart แต่ยังไม่ได้แก้ให้ tracker
  รู้จักแยก source เหมือน hawkcast.py — เป็นความเสี่ยงที่ยังเหลืออยู่ (log noise
  เท่านั้น ไม่ใช่ data loss)

## 2026-08-14 (ต่อ x2)

### เปลี่ยน: Hawkcast Bridge เป็น tokenless (Extension→Bridge) + rotate secret (Bridge→Backend)

- Operator ตัดสินใจใหม่: Extension→Bridge ไม่ต้องใช้ token อีกต่อไป (secret เดิมอยู่ใน
  `chrome.storage.local` ของ browser) เปลี่ยนไปพึ่ง network isolation แทน (Bridge ต้อง
  เข้าถึงได้เฉพาะ Tailscale/LAN เท่านั้น ไม่เคยผ่าน Funnel หรืออินเทอร์เน็ตสาธารณะ)
- `hawkcast-bridge-v2.1/hawkcast_bridge.py`: ลบ `HAWKCAST_BRIDGE_TOKEN`/`_check_token`
  ออกทั้งหมดจากทุก endpoint (`/ingest`, `/status`, `/events`, `/heats`, `/latest`,
  `/live/{heat_id}`, `/ranking/{heat_id}`) และลบ fail-closed startup guard ของ token นี้
- **พบและแก้ gap ที่ไม่เคยมีมาก่อน**: Bridge ไม่เคย forward ข้อมูลไปที่ backend เลย แม้
  systemd unit จะเตรียม `HAWKCAST_YRAT_URL`/`HAWKCAST_YRAT_TOKEN` ไว้ก็ตาม — เพิ่ม
  `_forward_to_yrat()` ให้ POST รายการ `type=gps` ไปที่ backend จริง แบบ best-effort
  (ไม่บล็อก/ไม่ทำให้ Extension ingest ล้มเหลวถ้า backend ไม่ตอบ)
- Rotate `HAWKCAST_YRAT_TOKEN`/`HAWKCAST_INTERNAL_TOKEN`: session ก่อนหน้าพิมพ์ค่า
  token เดิมออกทาง terminal โดยไม่ตั้งใจ (ถือว่ารั่วแล้ว) — generate ค่าใหม่, ตั้งค่าใน
  `backend/.env` แล้ว, เตรียม `tools/setup-hawkcast-bridge-env.sh` ให้ operator รันด้วย
  sudo เพื่อตั้งค่าฝั่ง Bridge ให้ตรงกัน (อ่านค่าจาก `backend/.env` เอง ไม่ต้อง
  copy/paste, ไม่ print ค่าเลย)
- ย้าย secret ออกจาก `.service` file ที่ทุกคนอ่านได้ (`-rw-r--r--`) ไปเป็น
  `/etc/hawkcast-bridge.env` (mode `600`, root:root) อ้างด้วย `EnvironmentFile=`
- แก้ bind address จาก `0.0.0.0:8090` เป็น tailscale interface IP ของเครื่องเท่านั้น
  (ยืนยันแล้วว่า Funnel ไม่เคย proxy พอร์ต 8090 อยู่แล้ว — แก้เพิ่มเติมเพื่อความปลอดภัย
  ระดับ bind/firewall ด้วย)
- ลบ `tools/fix-hawkcast-bridge-token.sh` เดิม (ล้าสมัยแล้ว จะเขียน
  `HAWKCAST_BRIDGE_TOKEN` กลับเข้าไปซึ่งโค้ดปัจจุบันไม่อ่านค่านี้อีกต่อไป)
- Extension source (`external/hawkcast-extension/`) แก้ไขจริง ไม่ใช่แค่เอกสาร: ลบ field
  `token`, header `X-Hawkcast-Bridge-Token`, และช่อง input "BRIDGE TOKEN" ออกจาก
  `background.js`/`options.js`/`options.html` ทั้งหมด — ยืนยันว่า Extension ไม่เคยรู้จัก
  `HAWKCAST_YRAT_TOKEN` เลย (grep ทั้ง source แล้ว)
- เพิ่ม test suite ใหม่ให้ `hawkcast-bridge-v2.1/` (ไม่เคยมี test มาก่อน) — 8 tests
  ยืนยัน tokenless ingest, forward-with-token, best-effort ไม่ raise เมื่อ backend ล่ม
- **เหตุการณ์ระหว่างทำงาน (แก้ไขแล้ว)**: คำสั่งตรวจสอบพลาดลบไฟล์ archive ข้อมูลการแข่งขัน
  จริง (`hawkcast-bridge-v2.1/data/hawkcast-bridge.jsonl`, 95,479 แถว, ไม่เคย commit เข้า
  git) กู้คืนสำเร็จครบทุกแถวจาก tool output buffer ทันที ไม่มีข้อมูลสูญหาย

## 2026-08-14 (ต่อ)

### แก้ไข: หน้าสาธารณะโดน 429 หลังย้ายออกจาก Supabase (production blocker)

- Root cause: `/public/catalog`, `/public/race`, `/public/archive/athlete-history`
  แชร์ `public_rate_limit` เดียวกัน (20/min, key ด้วย IP) — เหมือนปัญหา
  rate-limit ของ endpoint ที่ login แล้วก่อนหน้านี้ทุกประการ: Tailscale Funnel
  รวม IP ของผู้เข้าชมทุกคนไว้เป็นค่าเดียว ทำให้ limiter นี้ไม่ได้จำกัดต่อคนเลย
  แต่จำกัด traffic รวมของทั้งเว็บสาธารณะไว้ที่ 20/min พิสูจน์จริงว่าเปิด 3 tab
  พร้อมกัน (ใช้งานปกติ) ทำให้ 15/36 request โดน 429 (42%)
- endpoint สาธารณะไม่มี Firebase UID ให้ key ด้วย (ไม่ login) จึงแก้แบบเดียวกับ
  endpoint ที่ login แล้วไม่ได้ — เปลี่ยนมาใช้ global-keyed limiter อย่างตรงไปตรงมา
  (`_global_key`) แทนที่จะแสร้งทำเป็นว่า IP คือ identity ต่อผู้เข้าชม บวก
  short-TTL response cache (`app/public.py: TTLCache`) เป็นการป้องกันหลักจริงๆ —
  catalog/race cache 5 วินาที, archive history cache 5 นาที (ข้อมูลเปลี่ยนไม่ได้
  แล้วหลัง import) แยก limiter เป็น 3 กลุ่มตามพฤติกรรมจริงที่วัดได้
  (`public_catalog_rate_limit`/`public_metadata_rate_limit` 600/min,
  `public_history_rate_limit` 300/min)
- เพิ่ม explicit bound `sample_seconds` (`Query(ge=1, le=60)`) ให้
  `/public/archive/athlete-history` เป็น defense-in-depth เสริมจาก SQL clamp
  ที่มีอยู่แล้ว
- ตรวจสอบแล้ว: frontend ไม่มี retry-on-429 หรือ duplicate fetch ที่ไม่จำเป็น
  อยู่แล้ว (ไม่ต้องแก้ฝั่ง frontend)
- ตรวจสอบ 404 ของรอบ `0fc27b82b6e749059bb1a3be31967b74` แยกต่างหาก: ถูกต้อง
  แล้ว เพราะรอบนี้ยังไม่จบ (`sailfish_status=10`) ไม่มีข้อมูลย้อนหลังให้แสดง
  ไม่ใช่ปัญหาเดียวกับ rate limit
- ทดสอบจริงผ่าน production Funnel: 3 tab พร้อมกัน 60 วินาที → 0/36 429;
  6 tab พร้อมกัน → 0/84 429; burst 700 request → 594 ผ่าน/106 โดน 429 ถูกต้อง
  (circuit breaker ยังทำงาน)
- Re-verify Firebase RTDB public-live rules บน production project จริง
  (`tracker-e732d-default-rtdb`, deploy แล้วโดย operator): anonymous อ่านรอบ
  public ได้ (200), อ่านรอบที่ไม่ได้ flag ไม่ได้ (401), เขียนไม่ได้เลย (401)

## 2026-08-14

### แก้ไข: หน้าสาธารณะ (/public) ยังพึ่ง Supabase อยู่ (production blocker)

- Root cause: หน้า `/public` เรียก Supabase RPC `get_public_race_catalog`
  (และอีก 4 RPC: `get_public_race`, `get_public_race_wind`,
  `get_public_wind_history`, `get_public_athlete_history`) ตรงจาก browser —
  Supabase dependency จุดสุดท้ายที่เหลือในระบบ พังสนิทหลัง Supabase project
  ถูกปิด (`net::ERR_NAME_NOT_RESOLVED`)
- เพิ่ม backend endpoint ใหม่ `GET /public/catalog`, `GET /public/race` (Local
  PostgreSQL) แทน RPC เดิมทั้งหมด รักษา visibility semantics เดิมทุกจุด
  (`matches.is_public`, `race_classes.public_live_enabled`/
  `public_history_enabled`, เงื่อนไข "รอรอบถัดไป" เมื่อยังไม่มีรอบใหม่)
- Live telemetry ระหว่างแข่งขันสดย้ายไปอ่าน Firebase RTDB ตรงจาก browser
  (เหมือนหน้า Live ที่ login แล้ว) กันด้วย security rule ใหม่ที่อนุญาตอ่านแบบ
  ไม่ login ได้เฉพาะรอบที่ backend ตั้ง `/publicRaces/{raceId}: true` ไว้จริง —
  ไม่ใช่ `.read: true` เปิดทุกรอบ ทดสอบ rule จริงผ่าน Firebase Local Emulator
  ครบ 6 เคส (ดู README "หน้าสาธารณะ — ไม่พึ่ง Supabase")
- ผลย้อนหลัง/CSV ของรอบที่จบแล้วใช้ `/public/archive/athlete-history` เดิม
  (Local PostgreSQL, มีอยู่แล้วจาก session ก่อนหน้า)
- ตัดกราฟลมแบบ time-series ระหว่างแข่งขันสดออกโดยตั้งใจ (RTDB ไม่ใช่
  time-series store) แสดงค่าปัจจุบันแบบ real-time แทน — ผลย้อนหลังยังแสดงครบ
  ทุกฟิลด์เหมือนเดิม
- Supabase client (`createClient`) ไม่ถูกเรียกใช้จากหน้า `/public` อีกต่อไป

## 2026-08-13

### แก้ไข: การนำเข้าผลการแข่งขันย้อนหลังล้มเหลว (production blocker)

- Root cause: `HistoryImportManager` ส่งข้อมูลที่ decode มาทั้งชุด (รวม
  `raw_runtime` ซึ่งตั้งใจไว้เฉพาะ live collector) เข้าตาราง archive
  `wind_readings`/`athlete_readings` ตรงๆ - คอลัมน์นี้ไม่มีอยู่จริงในตาราง
  archive (ถูกตัดออกไปแล้วตั้งแต่ขั้นตอน ArchiveManager เดิม) ทำให้ asyncpg
  ขึ้น `UndefinedColumnError` ทุกครั้งที่นำเข้า
- แก้โดยกรองคอลัมน์ที่ส่งเข้า DB ให้ตรงกับ schema จริงก่อนบันทึก
  (`app/history.py`: `ATHLETE_READING_COLUMNS`/`WIND_READING_COLUMNS`)
- พบและแก้ปัญหาที่ซ่อนอยู่เพิ่มอีก 2 จุดในตารางเดียวกัน ก่อนที่จะไปเจอตอน
  import จริง:
  - คอลัมน์ `id` ของทั้งสองตารางไม่มี default (ออกแบบไว้ให้ ArchiveManager
    ใส่ id เดิมจาก Supabase เสมอ) - เพิ่ม sequence-backed default แบบ
    additive (`migrations/0001_archive_readings_id_default.sql`)
  - ไม่มี unique constraint รองรับ `ON CONFLICT` ที่ HistoryImportManager
    ใช้ตอน retry - เพิ่ม unique index แบบ additive ในไฟล์เดียวกัน
- แก้เพิ่ม: import สำเร็จแล้วแต่ไม่เคยตั้งค่า `races.archived_at` ทำให้หน้า
  Replay/ดาวน์โหลด CSV (ซึ่งอิงจากฟิลด์นี้เพื่อเลือกอ่านข้อมูลจากตาราง
  archive แทน live telemetry) ยังคงว่างเปล่าแม้ import จะสำเร็จแล้ว - ตอนนี้
  ตั้งค่า `archived_at` พร้อมกับ `history_imported_at` เมื่อ import เสร็จ
- ตรวจสอบแล้ว: การนำเข้าประวัติทำงานเป็นอิสระจาก live collector/WebSocket
  token อยู่แล้ว (ไม่แตะ collector เลย) และ auto-arm สำหรับรอบสถานะ 10/50
  ตอน Sync เป็นพฤติกรรมที่ตั้งใจไว้ตั้งแต่ต้น ไม่ใช่ regression จากงานนี้
- ทดสอบจริงกับรอบที่ import ล้มเหลวจริงใน production
  (`7f5a436d24f94de391864c2abdea8d64`): import สำเร็จ 124,386 athlete rows,
  3,205 wind rows, retry ซ้ำ 2 รอบได้ผลลัพธ์เท่าเดิมทุกครั้ง (idempotent)

## 2026-07-30

### VMC (Velocity Made Good on Course)

- รายงานค่า VMC จาก field ดิบของ runtime โดยตรง (`runtime[27]`) ตามที่กรรมการ
  ต้องการดู ไม่คำนวณ bearing/finish-line เพิ่มเติม
- Backfill ค่า VMC ย้อนหลังให้ข้อมูลเก่าทั้งหมด

### หน้าการตั้งค่า

- เพิ่มคำแนะนำการใช้งานแบบละเอียดของแต่ละหน้าในหน้าตั้งค่า

### หน้าควบคุม (Control)

- กด Sync แล้วเตรียมเก็บข้อมูล (arm) ให้อัตโนมัติสำหรับรอบสถานะ 10/50
- เปิดบาง endpoint (sync/discover ของรอบ, ประวัติการนำเข้า, การตั้งค่าเผยแพร่)
  ให้ใช้งานได้โดยไม่ต้องต่อ Tailscale ส่วน endpoint ที่ควบคุม Collector โดยตรง
  ยังคงต้องต่อ Tailscale เท่านั้น
- นำเข้าผลการแข่งขันย้อนหลังอัตโนมัติหลังรอบจบ (แก้จุดที่เชื่อมระบบไว้แต่ไม่เคยทำงานจริง)
  และลดเวลารอจาก 90 นาทีเหลือ 20 นาที
- ซ่อนรอบที่จบแล้วออกจากรายการหน้าควบคุม

### ระบบ Retention + Archive (ป้องกันฐานข้อมูลเต็ม)

- ล้างข้อมูล `raw_runtime` อัตโนมัติ 1 วันหลังรอบจบ (ข้อมูลที่ถอดรหัสแล้วยังอยู่ครบ)
- ย้ายข้อมูลเต็มรูปแบบไปเก็บที่ฐานข้อมูล Postgres บน `ai-brain` หลังจากอายุเกิน 7 วัน
  แล้วลบออกจาก Supabase เพื่อรักษาพื้นที่ให้อยู่ในโควตาฟรี
- หน้า History และ Public ยังดูข้อมูลย้อนหลังของรอบที่ archive แล้วได้ตามปกติ
  ผ่าน endpoint ใหม่บน backend

### Rate limiting

- เพิ่ม rate limit ให้ครบทุก endpoint ของแอดมินที่ยังไม่มีมาก่อน
- endpoint สาธารณะสำหรับดูข้อมูลย้อนหลังของรอบที่ archive แล้วใช้ขีดจำกัดที่เข้มกว่า
  (แยกจากของแอดมิน) เพื่อป้องกันฐานข้อมูล archive ถูกถล่ม
- แก้ไม่ให้ตัวจำกัด rate ค้างข้อมูลของ IP เก่าไว้ในหน่วยความจำตลอดไป

### ย้ายฐานข้อมูล Supabase

- ย้ายไปโปรเจกต์ Supabase ใหม่หลังโปรเจกต์เดิมเต็มพื้นที่ฟรี (500MB) จนใช้งานไม่ได้

## 2026-07-29

### การแข่งขันสด

- เพิ่มหน้าติดตามการแข่งขันสดสำหรับรอบที่ SailFish มีสถานะ `50` หรือกำลังแข่งขัน
- รอบสถานะ `10` ที่ Admin กดเตรียมเก็บข้อมูลแล้วจะแสดงในหน้าการแข่งขันสด
  พร้อมสถานะ Collector, WebSocket และข้อความว่ากำลังรอ Start
- แสดงแผนที่การแข่งขัน ตำแหน่งนักกีฬา และทุ่นลมสำหรับสมาชิกที่เข้าสู่ระบบ
- เพิ่มตารางลมพร้อมตัวเลือกเวลาจริง, 3 นาที, 5 นาที และ 10 นาที
- เพิ่มตารางนักกีฬาที่แสดง SOG, COG และค่าทิศทุ่นลม − COG
- หน้า Public สามารถเลือกนักกีฬาเพื่อดู SOG, COG, ความเร็วลม, ทิศลม,
  มุมเส้นทางเทียบลม และกราฟตามเวลา
- หน้า Dashboard รับการเปลี่ยนแปลงจาก Supabase Realtime และโหลดข้อมูลใหม่เมื่อ
  นักกีฬา ลม หรือสถานะ Collector เปลี่ยน
- บันทึก Audit Log เมื่อสมาชิกเปิดดูหน้าการแข่งขันสด

### ระบบ Track และ GPS ก่อนเริ่มการแข่งขัน

- เพิ่มตัวตรวจ Snapshot ก่อนเริ่มการแข่งขันทุกประมาณ 5 วินาที
- ตรวจสถานะ Track/GPS แยกตามรอบการแข่งขันและนักกีฬา
- รองรับกรณีเลข Track ของนักกีฬาคนเดิมเปลี่ยนไปในแต่ละการแข่งขัน
- หน้า Public แสดงเฉพาะสถานะภาพรวมว่าเปิดระบบติดตามแล้ว
- จำกัดเลข Track จำนวน GPS ออนไลน์ และสถานะรายเครื่องให้ Admin เท่านั้น
- ไม่เปิดเผยพิกัดก่อนการแข่งขันผ่าน Public API

### ข้อมูลย้อนหลัง

- เพิ่มการเลือกรายการแข่งขัน ประเภทเรือ รอบ และนักกีฬา
- เพิ่มการนำเข้าข้อมูลย้อนหลังจาก SailFish หลังจบรอบ
- แก้การนำเข้า Athlete batch ให้รองรับข้อมูลที่มี schema ต่างกัน
- เพิ่มข้อมูลลมย้อนหลังและทิศลมล่าสุดของรอบ
- เพิ่ม SOG, COG, มุมเทียบลม และกราฟความเร็วรายนักกีฬา
- Public History จะแสดงเฉพาะรอบสถานะ `99` ที่นำเข้าสำเร็จและ Admin อนุญาต

### หน้าควบคุมและการเผยแพร่

- ปรับลำดับการทำงานเป็น รายการแข่งขัน → ประเภทเรือ → รอบการแข่งขัน
- เพิ่มการค้นหารายการจาก SailFish และ Sync รอบใหม่
- เพิ่มคำสั่งเตรียมเก็บข้อมูล, เริ่มด้วยตนเอง, หยุด และลองใหม่
- เพิ่มการเปิดเผย Public ระดับรายการและประเภทเรือ
- แยกสิทธิ์เผยแพร่การแข่งขันสดออกจากข้อมูลย้อนหลัง
- เพิ่มสถานะการเชื่อมต่อ `ai-brain` ผ่าน Tailscale

### Backend และฐานข้อมูล

- เพิ่ม FastAPI Collector พร้อมสถานะ
  `idle → armed → waiting_for_start → recording → finishing → completed/error`
- เพิ่มการตรวจสถานะ SailFish `10` รอเริ่ม, `50` กำลังแข่งขัน และ `99` จบแล้ว
- เพิ่มการ reconnect WebSocket และ subscribe หัวข้อ Athlete, Wind และ Race Control
- เพิ่มตาราง normalized readings, latest state, raw messages, data quality และ audit logs
- เพิ่ม History Import scheduler และระบบ retry
- เปิด RLS และแยกสิทธิ์ `viewer`, `admin`, Public และ Backend service role
- จำกัดข้อมูลควบคุม Backend ผ่าน Tailscale เท่านั้น

### การแสดงผลและภาษา

- แปลเมนูและข้อความหลักเป็นภาษาไทย
- ปรับหน้าควบคุมและ Public ให้รองรับโทรศัพท์มือถือ
- เพิ่มคำอธิบายสถานะว่างและปุ่มนำผู้ดูแลไปยังหน้าควบคุม

### ข้อควรทราบก่อนทดสอบการแข่งขันสด

- ต้องตั้งค่า `SAILFISH_LIVE_TOKEN` บน `ai-brain`
- Admin ต้องกด **เตรียมเก็บข้อมูล** ให้รอบปัจจุบันก่อนเจ้าของสนามกด Start
- หน้า **การแข่งขันสด** แสดงรอบสถานะ `10` เมื่อกดเตรียมเก็บข้อมูลแล้ว
  และเปลี่ยนเป็นหน้าข้อมูลเต็มเมื่อสถานะเปลี่ยนเป็น `50`
- ข้อมูลสดจะสมบูรณ์เมื่อ Collector อยู่สถานะ `recording` และ WebSocket เชื่อมต่อ

## 2026-07-28

### เริ่มต้นระบบ

- สร้างโครง Next.js + TypeScript สำหรับ Vercel
- สร้าง FastAPI Backend สำหรับ `ai-brain`
- เชื่อม Supabase PostgreSQL, Auth และ Realtime
- เพิ่ม Docker Compose, health check และการตั้งค่า Tailscale Serve
- เพิ่มโครงสร้างฐานข้อมูลและนโยบายความปลอดภัยเริ่มต้น
