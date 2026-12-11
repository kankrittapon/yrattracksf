# CONTEXT — ภาษาของโดเมน YRAT Track SF

ไฟล์นี้คือ "พจนานุกรมกลาง" ของโปรเจกต์ ใช้คู่กับการ grill แผนงาน (grill with docs):
ทุกครั้งที่คุยแผนแล้วคำไหนกำกวม ให้ตัดสินที่นี่ แล้วบันทึกการตัดสินใจใหญ่เป็น ADR ใน [`docs/adr/`](docs/adr/)
รายละเอียดเชิงลึกของ SailFish อยู่ใน [`docs/sailfish/`](docs/sailfish/README.md)

## ภาษา (Language)

### การแข่งขัน

| คำที่ใช้ | ความหมาย | ชื่อใน SailFish | อย่าใช้ |
|---|---|---|---|
| **Match** | รายการแข่งขัน 1 งาน (หลายวัน หลายรุ่น) | `match` / 赛事, `matchCd` | "งาน", "event" ปนกัน |
| **Venue** | พื้นที่จัดแข่ง = จุดศูนย์กลางของ Match (`centerLat/centerLng`) **ไม่ใช่สนาม** | 地图选择 | "สนาม" ในความหมายนี้ |
| **Class** | รุ่นเรือในรายการ เช่น ILCA6, Optimist | `level` / 级别, `levelCd` | "level" ในเอกสารของเรา |
| **Team** | ผู้แข่ง 1 ลำ (sailNo, ประเทศ, อุปกรณ์ default) | `team` / 参赛队 | "athlete" ใน DB ของเราหมายถึงสิ่งเดียวกัน |
| **Race** | การแข่ง 1 รอบของ 1 Class | `race` / 比赛, `raceCd` | "round" (ใน SailFish `rounds` คือหมายเลขรอบ) |
| **Race status** | `10` ยังไม่เริ่ม, `50` กำลังแข่ง, `99` จบ | `status` | |

### สนาม (Course)

| คำที่ใช้ | ความหมาย | ชื่อใน SailFish |
|---|---|---|
| **Course** | ลำดับการอ้อมทุ่น เขียนเป็น **course string** เช่น `1-4s/4p-1` (ไม่รวม Start/Finish) | `searoute`, `searouteRole` |
| **Course template** | Course ในคลังกลางที่คัดลอกไปใช้ได้ | standard-searoute |
| **Potential courses** | Course หลายแบบที่ Race หนึ่งเตรียมไว้ เลือกจริงตอนเริ่ม | `searouteCdOptionList` |
| **Mark** | ทุ่น 1 ลูกในรอบ — ผูกกับ **Device** หรือเป็น **Fixed waypoint** | race-searoute, `navigationMarkType` SD/FIXED |
| **Gate** | 2 Mark ที่เรือต้องผ่านระหว่างกลาง เขียน `4s/4p` | `/` ใน course string |
| **Start line** | Gate ระหว่าง **Start Boat** (`startA`, บังคับ) กับ **Start Pin** (`startB`) | 起航线BO/BP |
| **Finish line** | Gate ระหว่าง **Finish Boat** (`finishA`) กับ **Finish Pin** (`finishB`) | 终点线BO/BP |
| **Special mark** | Mark ที่แสดงแต่ไม่อยู่ในลำดับ หรือ Mark ที่อ้อมไม่ใช่แบบ port | `searouteSpecialPointList` |
| **Rounding** | วิธีผ่าน Mark: `left`=Port (ค่าเริ่มต้น), `right`=Starboard, Lng, Lat | `rollType` |
| **Leg** | ช่วงระหว่างจุด 2 จุดติดกันใน `Start-<course>-Finish`; จำนวน leg = จำนวน `-` ใน course + 2 | |
| **Leg type** | `0` ต้นลม, `1` ตามลม, `2` ลมข้าง, `4` ลมข้างกราบซ้าย (เฉพาะ leg แรก) | `windType`, race `searoute` |
| **Windward axis** | ทิศอ้างอิงต้นลม = ทิศของ leg 1 (Start → Mark 1) | `getWindwardBearing` |
| **Layline** | เส้นจากทุ่นเป้าหมายที่มุม ± layline angle | `drawLayLine` |
| **Target mark** | ทุ่นถัดไปของแต่ละเรือ (server คำนวณ) | runtime `[14]`, `[15]` |

### ข้อมูลและตัวชี้วัด

| คำที่ใช้ | ความหมาย | แหล่ง |
|---|---|---|
| **Runtime row** | array ต่อเรือต่อเวลา ที่ SailFish ส่งมา ดู [ตาราง index](docs/sailfish/06-runtime-fields.md) | `team.runtime`, `SAIL_DATA_BATCH_P` |
| **SOG / COG** | ความเร็ว/ทิศเหนือพื้น | `[10]` / `[16]` |
| **Max SOG** | SOG สูงสุดสะสมของรอบ (ไม่เคยลดลง) | `[27]` |
| **VMC** | ความเร็วเข้าหาทุ่นเป้าหมาย ติดลบได้ | `[30]` → `vmc_knots` ([ADR-0001](docs/adr/0001-vmc-from-runtime-index-30.md)) |
| **VMG (SailFish)** | ความเร็วตามแกนลมที่ SailFish คำนวณ | `[40]` (เรายังไม่ได้ใช้) |
| **Upwind VMG (ของเรา)** | VMG ที่เราคำนวณเองจากทิศลมของทุ่นวัดลม | `upwind_vmg_knots` |
| **DTF / DTL** | ระยะถึงเส้นชัย / ระยะตามหลังผู้นำ | `[24]` / `[25]` |
| **OCS** | ออกตัวก่อนสัญญาณ | `[9]` overTime |
| **Race kernel** | ส่วนฝั่ง server ที่ตัดสินการอ้อมทุ่น, OCS, อันดับ, DTF/DTL | SailFish server; ของเรายังไม่มี ([ADR-0005](docs/adr/0005-own-race-kernel-with-sailfish-ground-truth.md)) |
| **Replay** | ข้อมูลรอบที่ประมวลผลแล้ว ต้องสร้างใหม่เมื่อเวลา start/finish หรือ course เปลี่ยน | `create-replay` |

### อุปกรณ์

| คำที่ใช้ | ความหมาย |
|---|---|
| **Device** | อุปกรณ์ที่มี `deviceCd` อยู่ใน device pool ของ Match (เรือ, ทุ่น, เรือกรรมการ, วัดลม) |
| **Tracker** | อุปกรณ์ของเราเอง YRATTracker-KV9 (repo `YRATRACKER`) — ESP32-C3 + A7670SA + L76K |
| **Wind instrument** | ทุ่นวัดลม; ต้องมี **main** 1 ตัวถ้ามีการใช้ |
| **Work ship** | เรือเจ้าหน้าที่ที่แสดงบนแผนที่ |
| **Store-and-forward** | Tracker เก็บจุด GPS ลง flash แล้วส่งย้อนหลังเมื่อกลับมามีสัญญาณ |
| **Dock** | แท่นชาร์จ 4 หน้าสัมผัส (VIN, GND, D+, D−) ซึ่งเป็นทางเดียวที่ใช้แฟลชเฟิร์มแวร์ด้วยสาย |

## ความสัมพันธ์

```text
Match 1─N Class 1─N Team
Match 1─N Course (template)          Match 1─N Device (pool)
Class 1─N Race
Race  N─N Course (potential) ── เลือก 1 ตอนเริ่ม = current course
Race  1─N Mark ──(device | fixed waypoint)
Race  1─N Race-team ──(device ของรอบนี้)
Race  1─N Wind instrument (main 1)   Race 1─1 View config
```

## ความกำกวมที่ตัดสินแล้ว

- **"VMC"**: เดิมเราอ่าน runtime `[27]` ซึ่งจริงๆ คือ Max SOG → เปลี่ยนเป็น `[30]` แล้ว ([ADR-0001](docs/adr/0001-vmc-from-runtime-index-30.md))
- **"สนาม"**: แยกเป็น **Venue** (จุดศูนย์กลาง) กับ **Course** (ลำดับทุ่น) เสมอ
- **"Generation Map"** มี 3 ความหมาย: ตัวเลือกพิกัดใน admin / การวาดแผนที่ฝั่ง browser / การสร้าง Replay ฝั่ง server ([05](docs/sailfish/05-track-rendering-and-replay.md))

## ความกำกวมที่ยังเปิดอยู่ (ใช้ตอน grill)

- **Rounding แบบ Lng/Lat**: นับเมื่อข้ามเส้นเมริเดียน/ขนานของทุ่น — ข้ามไปทางไหน? ใช้กับ gate ได้ไหม?
- **`firstLegBearing`** ที่บวกเข้ากับ windward axis มาจากไหน (manual wind `windCog`?)
- **Leg type `2` ใน leg แรก** = ลมเข้ากราบขวา แต่ใน leg อื่น = ลมข้างทั่วไป — ระบบของเราจะใช้รหัสเดียวกันไหม
- **Runtime จาก REST vs WebSocket**: layout เดียวกันหรือไม่ (ยืนยันแล้วเฉพาะ index 10/16/17/18/22)
