# แผนที่ Live/Replay และการสร้างรีเพลย์ ("Generation Map")

> ที่มา: วิเคราะห์แบบ static จาก bundle ของ `sf-admin` และ `appX.min.js` (แตกด้วย `tools/sf-site-map/unpack_hippo.py`) — ไม่ได้ยิง request ไป saill.cn ข้อมูลดิบและหลักฐานอยู่ใน [`sailfish-site-map/`](../../sailfish-site-map/README-TH.md)


มี 3 เรื่องที่มักเรียกรวมกันว่า "สร้างแผนที่":

## แผนที่ใน admin = แค่ตัวเลือกพิกัด

Leaflet + Bing tile จาก `sfcdn.cn` ใช้เลือกศูนย์กลางรายการเท่านั้น ([02](02-match-wizard-and-venue.md)) — **ไม่มีการวาดสนาม/ทุ่นใน admin**
ทุ่นถูกกำหนดด้วย "อุปกรณ์" หรือ "พิกัดตัวเลข" แล้วไปปรากฏบนหน้า track เอง

## แผนที่บนหน้า Live/Replay track = วาดฝั่ง browser ทั้งหมด

หน้า `open_trac.html` / `chart_trac.html` (`appX.min.js` ถูก pack ไว้ — แตกแบบ static ด้วย `tools/sf-site-map/unpack_hippo.py`
ซึ่งเป็น Python ล้วน ไม่รันโค้ดจากไฟล์ แล้วอ่านโค้ดเต็ม; รายละเอียดเรื่องสนามอยู่ใน [03](03-course-definition.md)):

1. โหลดข้อมูลรอบ: `getRace` (ข้อมูลรอบ + ทุ่น + ทีม + view config) และ `getRouteInfo`
2. โหลดตำแหน่ง: live = `live2/getRaceDatas?time=` ทุกช่วงสั้นๆ; replay = `replay2/getEncryptionReplayData` เป็น **ก้อนตามช่วงเวลา** (`timeSpan` นาที, `timestamp`, `asTime`)
   ข้อมูลถูกบีบอัดด้วย **LZString** (ตรงกับ `backend/app/decoder.py` ของเรา) และถอดใน **Web Worker pool** (`_pullWorkerPool`, จำนวนเธรดตั้งใน view config)
3. วาดด้วย **Leaflet** (+ปลั๊กอินหมุนแผนที่, MiniMap) บน **canvas**: tile แบบ vector / satellite จาก `sfcdn`
4. ฝั่ง client **วาด** เส้นทางระหว่างทุ่นตามลำดับ `searouteRole`, เส้น start/finish, **laylines**, **ladder lines**, **leader line**, กราฟลม (ECharts), วิดีโอ (xgplayer HLS)
   และสรุปราย leg / SOG-VMG เฉลี่ย — แต่ **ทุ่นเป้าหมาย, ระยะถึงเส้นชัย (DTF), ระยะตามผู้นำ (DTL), อันดับ, OCS คำนวณมาจาก server แล้ว** (อยู่ในแต่ละแถวข้อมูล ดู [06](06-runtime-fields.md))
5. การแสดงผลทั้งหมดควบคุมด้วย **View config ของแต่ละรอบ** (`update-view-config`, ค่าเริ่มต้นตามประเภทการแข่ง `get-common-view-config?raceType=`):
   ช่วง zoom/zoom ต่อเนื่อง, หมุนแผนที่, renderer ประสิทธิภาพสูง, tile เริ่มต้น (vector/satellite), เส้นตาราง lat/lng, เส้นแบ่งกลางวัน-กลางคืน,
   ชั้นแผนที่เดินเรือ, ชั้นอากาศ, เข็มทิศลม, เส้นอ้างอิง, leader line, laylines + มุม default, ปุ่ม "ติดตาม"/"มุมมองอิสระ",
   มุมมองเริ่มต้น (พื้นที่เรือ/พื้นที่สนาม), countdown, leg ต้นลมเริ่มต้น, ระยะเวลาโหลดต่อครั้ง (นาที), cache บนมือถือ, จำนวนเธรด,
   ขนาดไอคอน, แสดงชื่อทีมตอนอ้อมทุ่น, แสดงเฉพาะ sailNo, ไฮไลต์ผู้นำ (อันดับ 1 / 3 / 5 / 8 / ทั้งหมด), แสดงทุ่นเป้าหมาย

## "生成回放" Generate Replay = งานคำนวณฝั่ง server

- ปุ่มในหน้า Race list → `POST /match/race/create-replay` body `{raceCd, matchCd, levelCd, rounds, readyTime}`
- ข้อความในระบบ: "งานสร้างรีเพลย์ถูกส่งเข้า **คิว** แล้ว จะทำงานเบื้องหลัง" — ยกเลิกได้เฉพาะที่ยังรอคิว (`stop-replay`)
- **ต้องสร้างใหม่ทุกครั้ง** ที่เปลี่ยนเวลา start, เวลา finish หรือเส้นทาง ("บันทึกแล้ว! มีผลหลังสร้างรีเพลย์ใหม่")
- งานนี้น่าจะคำนวณการอ้อมทุ่น/leg/อันดับ/รายงาน แล้วตัดเป็นก้อนเวลาที่บีบอัดไว้ให้ `getEncryptionReplayData` เสิร์ฟ
  (log ของงานนี้อยู่ที่ "race kernel log": `race-kernel-log/page`, `getRacePollingInfo`)
- ผลลัพธ์ที่ได้แก้ด้วยมือได้ภายหลัง: **รายงานการ start** (start delay, ตำแหน่งบนเส้น start, ออกก่อนเวลา OCS, ความเร็วตอนข้ามเส้น, ระยะจากเส้นตอนปืน)
  และ **รายงานราย leg** (เวลา, ระยะ, ทิศลม/ความเร็วลม, ความเร็วสูงสุด/เฉลี่ย, VMG) พร้อมประวัติและย้อนคืน (`race-report/*`), ลำดับเข้าเส้นชัย (`finishOrder`), ส่งออก ODF

## ระบบคำนวณเรขาคณิตของสนามอย่างไร (จากโค้ดหน้า track)

- **ปลาย leg ที่เป็น gate** = จุดกึ่งกลางของ 2 ทุ่น (คำนวณบนระนาบ Web Mercator) — เส้น start/finish ก็ใช้จุดกึ่งกลางเช่นกัน
- **ทิศของ leg** = มุมจากจุดต้นไปจุดปลาย (บน Mercator) แล้วเก็บแยกจุดปลายสองฝั่งของ gate ไว้วาด
- **ทิศต้นลมอ้างอิง (windward bearing)** = ทิศของ **leg 1 (Start → ทุ่น 1)** + `firstLegBearing` (ถ้ามี)
  ถ้ามีตำแหน่งทุ่นที่ server ส่งมา (`markpositions`) ก็ใช้แทน — **VMG บนหน้า track คิดเทียบกับแกนนี้** ไม่ใช่ทิศลมจากทุ่นวัดลมโดยตรง
- **Laylines**: วาดจากทุ่นเป้าหมายไปที่ `ทิศ leg + 180° ± มุม layline` (มุมตั้งได้ใน view config และในเมนูผู้ชม)
  ถ้ามุมระหว่างลมกับ leg อยู่ในช่วงลมข้าง จะวาดจางลงและกลับด้าน; ความยาว ≈ ความยาว leg × มุม/90 ÷ cos(มุม)
- **Ladder lines** = เส้นตั้งฉากกับลมเป็นขั้นๆ ตามระดับ zoom (50–300 ม.), **Leader line** = เส้นแสดงตำแหน่งผู้นำ
- **วงรอบทุ่น (zone)**: ผู้ชมเปิด/ปิดและตั้งรัศมีได้ 5–40 ม. (ใน view config เรียก "รัศมี (2 เท่าความยาวเรือ) ต่างกันตามชนิดเรือ")
- **เส้นแนะนำ Start → ทุ่น 1** (场地赛参照线) และ **เข็มทิศลม** แสดงได้ตาม view config
- **ระยะถึงเส้นชัย (DTF) แบบ client** = ฉายตำแหน่งเรือลง leg ปัจจุบัน แล้วรวมความยาว leg ที่เหลือผ่านจุดทุ่น/กลาง gate
- **การแข่งทางไกล**: `getRouteInfo` ส่ง `gpsLocations` (เส้นทางแนะนำ วาดเป็นแถบสีเขียวกว้าง 16 px) และ `gpsMarkers` (`[lat, lng, ข้อความ, ระยะ, หน่วย, ชื่อ, ตำแหน่ง, สไตล์]`) เป็นหลักระยะทาง

## ลำดับเหตุการณ์ของสนามระหว่างแข่ง (ข้อความ WebSocket สถานะ)

หน้า track ต่อ WebSocket แบบ STOMP (heartbeat 10 วินาที) แล้วรับข้อความสถานะ:

| status | ผล |
|---|---|
| `0` | reset ข้อมูลทั้งหมด |
| `10` | ตั้ง/เปลี่ยนเส้นทาง — ข้อความมี `searouteRole` ใหม่ → วาดสนามใหม่ทันที |
| `50` | ปล่อยเรือออกตัว — ตั้งเวลา countdown (`time − countdown`) |
| `99` | จบ — ถ้ามี `newRaceCd` (สร้างรอบถัดไปจาก finish-and-copy) หน้าจอนับถอยหลังแล้วพาไปรอบถัดไปเอง |
