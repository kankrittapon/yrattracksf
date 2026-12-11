# ข้อมูลที่ยังต้องเก็บเพิ่ม

เรียงตามความสำคัญต่อการทำระบบของเราเอง ทุกข้อเป็นการ **อ่านอย่างเดียว** (GET หรือ subscribe)
และควรทำ **นอกช่วงแข่ง** ยกเว้นข้อที่ต้องจับระหว่างแข่งจริง (ระบุไว้)

## ต้องเก็บ (บล็อกงาน race kernel / ingest)

| # | ข้อมูล | ทำไมต้องมี | วิธีเก็บ | ช่วงเวลา |
|---|---|---|---|---|
| G1 | **runtime row ดิบ** ทุก index (ไม่ใช่แค่ที่เรา normalize) จากทั้ง REST `getRaceDatas` และ WebSocket `SAIL_DATA_BATCH_P` | ยืนยันว่าสอง layout ตรงกัน และ index 30 (VMC), 9, 13–15, 24–31, 40, 50 มีค่าจริง; ตอนนี้ `raw_runtime` ถูกล้างหลัง 24 ชม. จึงไม่มีตัวอย่างเหลือ | เก็บ fixture ไฟล์ JSON/บันทึก frame ลง `backend/tests/fixtures/` (ตัดชื่อทีมออกได้) | ระหว่างแข่ง |
| G2 | **WebSocket `BUOY_DATA_<raceCd>`** (`pointIndex`, `timestamp`) และ `RACE_CONTROL_<raceCd>` (status 0/10/50/99, `searouteRole`, `newRaceCd`) | เป็นเวลาอ้อมทุ่น/เปลี่ยน course จริงจาก race kernel ของ SailFish = **ground truth** สำหรับทดสอบ kernel ของเรา | subscribe อย่างเดียว บันทึกพร้อม timestamp | ระหว่างแข่ง |
| G3 | **ผลการแข่งที่จบแล้ว**: อันดับเข้าเส้นชัย, OCS, รายงาน start/leg (`race-report/*`, `finishOrder`), log ของ kernel (`race-kernel-log`) | ground truth ระดับผลลัพธ์ เทียบกับ telemetry ที่เราเก็บไว้ใน PostgreSQL | GET หลังแข่ง ต่อ race ที่มี telemetry ในฐานข้อมูล | หลังแข่ง |
| G4 | **Replay data** (`replay2/getEncryptionReplayData`) 1 รอบเต็ม | รู้ layout และการแบ่งก้อน (`timeSpan`) เพื่อออกแบบ replay ของเรา และเป็นข้อมูลความละเอียดเต็มของรอบ | GET ตามช่วงเวลา | หลังแข่ง |

## ควรเก็บ (ใช้กำหนดค่าเริ่มต้นของระบบเรา)

| # | ข้อมูล | ใช้ทำอะไร |
|---|---|---|
| G5 | คลังเส้นทางมาตรฐาน `/match/standard-searoute/page` (ชื่อ, course string, รูป, special mark) | ชุด Course template เริ่มต้น |
| G6 | dictionary `leg_type` และ dict อื่นที่ฟอร์มใช้ (`system/dict-data`) | ค่าของ `firstLegType` ที่ยังไม่รู้ |
| G7 | `/datacenter/leg-dictionary/group-list` | ชุด leg type ของเส้นทางวิเคราะห์ |
| G8 | `get-common-view-config?raceType=` ทั้งแบบสนามและทางไกล | ค่าเริ่มต้นของ view config (มุม layline, zoom, เวลา countdown ฯลฯ) |
| G9 | `getRouteInfo` ของรอบทางไกล 1 รอบ | รูปแบบ `gpsLocations` / `gpsMarkers` |
| G10 | course + mark ของรอบที่เราเคยแข่ง (race-searoute ต่อรอบ) | ชุดทดสอบเรขาคณิต gate / Start-Finish |

## ไม่ต้องเก็บตอนนี้

- หน้าที่บัญชีเราไม่มีสิทธิ์ (สถิติรุ่น, ส่งข้อมูลทีมชาติ, แก้รายงาน, device ทั้งหมด) — ต้องใช้บัญชีสิทธิ์สูงกว่า และไม่จำเป็นต่อ MVP
- โปรโตคอลระหว่างอุปกรณ์ SailFish กับ server — เราจะใช้ Tracker ของเราเอง
- ระบบทุ่นอัตโนมัติ (arm/loiter) — เป็นฮาร์ดแวร์อีกประเภท

## ข้อมูลจากฝั่งเราเองที่ต้องวัด (ไม่เกี่ยวกับ SailFish)

| # | ข้อมูล | วิธี |
|---|---|---|
| M1 | กระแสเฉลี่ยของ Tracker ตามโปรไฟล์แข่ง (บันทึก 1 Hz, ส่งทุก 5 วินาที) | วัดบนบอร์ดต้นแบบ |
| M2 | สัญญาณ LTE กลางทะเล (B28/B5/B8) ตามเส้นทางแข่งจริง | ทดสอบภาคสนามพร้อม log RSRP |
| M3 | ความแม่นของ L76K เทียบอุปกรณ์ SailFish บนเรือลำเดียวกัน | ติดคู่กัน 1 รอบ |
| M4 | latency จาก Tracker → server → หน้าเว็บ | timestamp ทุกช่วง |
