# แผน Refactor: SailFish + sailfish-race-intelligence → แพลตฟอร์ม Rust

**เป้าหมาย:** ระบบเดียวของเราเองที่ (1) ทำสิ่งที่ SailFish ทำ — ตั้งค่าการแข่ง, สนาม, race kernel, live/replay
และ (2) ทำสิ่งที่ repo นี้ทำอยู่ — collector, telemetry history, ลม, HawkCast, public API —
เขียนใหม่เป็น **Rust native** และรับข้อมูลจาก **Tracker ของเราเอง** ได้โดยตรง
สถานะ: **ข้อเสนอ** — ตัดสินใจหลักอยู่ใน [ADR-0002](adr/0002-rust-native-platform.md) ใช้เอกสารนี้ตอน grill

## สิ่งที่ต้องย้าย / สร้าง

| ที่มา | ส่วน | ปัจจุบัน | ในระบบ Rust |
|---|---|---|---|
| repo นี้ | ดึงข้อมูล SailFish (REST + WebSocket STOMP + LZString) | `backend/app/sailfish.py`, `collector.py`, `decoder.py` | crate `source-sailfish` — ใช้ระหว่างที่ยังแข่งบน SailFish |
| repo นี้ | HawkCast bridge | `hawkcast.py`, `hawkcast-bridge-v2.1/` | crate `source-hawkcast` |
| repo นี้ | เก็บ telemetry / history / archive | `local_db.py`, `history.py`, `archive.py` (PostgreSQL) | crate `store` (sqlx) — **ใช้ schema เดิมก่อน** |
| repo นี้ | ลมอัตโนมัติ, auto-arm, public API, auth | `wind_auto.py`, `auto_arm.py`, `public.py`, `main.py` | crate `api` (axum) |
| repo นี้ | live push | Firebase RTDB (`firebase_live.py`, `live_sync.py`) | WebSocket ของเราเอง หรือคง Firebase — **คำถามเปิด** |
| SailFish | Match / Class / Team / Device pool / Race | — ([01](sailfish/01-data-model.md), [02](sailfish/02-match-wizard-and-venue.md)) | crate `domain` + หน้า admin |
| SailFish | Course string, template, mark, gate, rounding, leg type | — ([03](sailfish/03-course-definition.md), [04](sailfish/04-race-setup.md)) | crate `course` |
| SailFish | เรขาคณิต: กลาง gate, แกนต้นลม, layline, DTF, VMC/VMG | client ของ SF ([05](sailfish/05-track-rendering-and-replay.md)) | crate `geo` — compile เป็น WASM ให้ frontend ใช้สูตรเดียวกันได้ |
| SailFish | **Race kernel**: อ้อมทุ่น, OCS, อันดับ, DTL, เข้าเส้นชัย | server ของ SF ([06](sailfish/06-runtime-fields.md)) | crate `race-kernel` ([ADR-0005](adr/0005-own-race-kernel-with-sailfish-ground-truth.md)) |
| SailFish | สร้าง replay เป็นคิว | server ของ SF | งาน background ใน `api` |
| YRATRACKER | รับข้อมูลจาก Tracker | ยังไม่มี | bin `ingest` (TCP/TLS) ใช้ crate `tracker-proto` ตัวเดียวกับ firmware |

Frontend (Next.js) **คงไว้** — เปลี่ยนแค่ backend ที่มันเรียก (ข้อเสนอ ไม่ใช่ข้อสรุป)

## โครง workspace ที่เสนอ

```text
platform/                      (cargo workspace)
├── crates/
│   ├── domain/        Match, Class, Team, Race, Device, Mark (+ serde)
│   ├── course/        parser course string แบบเดียวกับ SailFish, leg, leg type, rounding
│   ├── geo/           geodesy + เรขาคณิตสนาม (no_std ได้ → WASM)
│   ├── race-kernel/   state machine ต่อเรือ: target mark, rounding, OCS, finish, ranking
│   ├── store/         sqlx PostgreSQL
│   ├── source-sailfish/  REST + STOMP + LZString
│   ├── source-hawkcast/
│   └── tracker-proto/ (git dependency จาก YRATRACKER/firmware)
└── bins/
    ├── collector/     แทน collector Python
    ├── api/           axum: REST + WebSocket live
    └── ingest/        รับ Tracker
```

ไลบรารีที่เสนอ: tokio, axum, sqlx (postgres), serde, reqwest, tokio-tungstenite, tracing, jsonwebtoken,
`lz-str` (LZString — **ต้องเทียบผลกับ Python `lzstring` ด้วย fixture จริงก่อน** [ยังไม่ยืนยัน])

## ลำดับการย้าย (strangler — Python ยังรันอยู่จนแต่ละส่วนผ่าน parity)

| ระยะ | งาน | ผ่านเมื่อ | เวลาโดยประมาณ* |
|---|---|---|---|
| 0 | **วัดก่อน** ว่าช้าตรงไหน (`backend/tools/telemetry_perf_test.py`) + เก็บ fixture ตาม [data-gaps](data-gaps.md) G1–G4 | มีตัวเลข baseline และไฟล์ทดสอบ | 1 สัปดาห์ |
| 1 | `source-sailfish` + `collector` เขียนตาราง**เดิม**, รันเงา (shadow) คู่ Python | แถวที่เขียนตรงกับ Python ทุกฟิลด์ (golden test) | 3–4 สัปดาห์ |
| 2 | `api` ทีละ endpoint, สลับ frontend ผ่าน proxy | test ของ backend เดิมผ่านกับ API ใหม่ | 3–5 สัปดาห์ |
| 3 | `domain` + `course` + หน้า admin (Match → Race → Course → Mark) | สร้างรอบได้เท่ากับ SailFish | 3–5 สัปดาห์ |
| 4 | `geo` + `race-kernel` เทียบ ground truth ของ SailFish | อันดับ/เวลาอ้อมทุ่น/OCS ตรงกับ SF ในรอบที่เก็บไว้ | 6–10 สัปดาห์ |
| 5 | `ingest` สำหรับ Tracker + จัดการอุปกรณ์/คำสั่ง/OTA rollout | Tracker ต้นแบบส่งข้อมูลขึ้นแผนที่ได้ | 3–5 สัปดาห์ (ขนานกับ firmware) |
| 6 | ปิด Python | ไม่มี endpoint/งานไหนเหลือ | — |

\* นักพัฒนา 1 คน + AI ช่วย — **เป็นค่าประมาณ** รวม MVP (ระยะ 0–4) ประมาณ **4–6 เดือน**
ซึ่งนานกว่าที่ประเมินไว้เดิม (2.5–4 เดือน) เพราะรวมการเขียน backend เดิม ~6,800 บรรทัด Python ใหม่ด้วย

## คำถามสำหรับการ grill

1. **ความเร็วที่ต้องการคืออะไร** — latency จาก GPS ถึงจอ? จำนวนเรือ/อุปกรณ์พร้อมกัน? เวลาสร้าง replay? ต้องมีตัวเลขเป้าก่อนเลือกว่าจะย้ายส่วนไหนก่อน
2. ถ้าส่วนที่ช้าคือ race kernel/replay (ยังไม่มีใน Python) — เขียน Rust ตั้งแต่แรกแล้ว**ค่อยย้าย** collector/API ทีหลังได้ไหม
3. คง Firebase RTDB สำหรับ live หรือทำ WebSocket เอง (ค่าใช้จ่าย vs ความซับซ้อน)
4. คง Supabase migrations เป็น source of truth ของ schema หรือย้ายไป sqlx migrations
5. Deploy เป็น binary เดียวหรือหลาย service (ตอนนี้ collector อยู่ใน Docker แยก)
6. ระหว่างย้าย จะไม่แตะระบบที่ใช้ในวันแข่งจริงยังไง (freeze window)
