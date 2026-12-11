# ตั้งค่ารอบแข่ง: ทุ่น, ทีม, ทุ่นวัดลม, เริ่มแข่ง, อุปกรณ์

> ที่มา: วิเคราะห์แบบ static จาก bundle ของ `sf-admin` และ `appX.min.js` (แตกด้วย `tools/sf-site-map/unpack_hippo.py`) — ไม่ได้ยิง request ไป saill.cn ข้อมูลดิบและหลักฐานอยู่ใน [`sailfish-site-map/`](../../sailfish-site-map/README-TH.md)


Wizard ของรอบแข่ง (`views/match/race/dialogs/step`) มี component: **Info → RaceSearoute → RaceTeam → RaceWindInstrument**

## Info (比赛信息)

| ฟิลด์ | ความหมาย |
|---|---|
| `levelCd`, `rounds` (เช่น `R1`), `groupName` | รุ่น / รอบ / กลุ่ม |
| `mode` | **帆船比赛模式** (โหมดแข่งเรือใบ — ต้องมีเส้นทาง/start/finish) หรือ **自由模式** (โหมดอิสระ — แค่ติดตาม ไม่ต้องมีเส้นทาง, API `race-searoute/updateFreeMode`) |
| `raceType` | **场地赛** (แข่งในสนาม/buoy race) หรือ **长航赛** (แข่งทางไกล) + `startArea`/`toArea` ชื่อจุดออก-ปลายทาง |
| `openFlag` | เผยแพร่หรือไม่ |
| `workShip` | จำนวนเรือเจ้าหน้าที่ |
| `windCog` | ทิศลมตั้งเอง — "ใช้เฉพาะเมื่อวางทุ่นไม่เป็นมาตรฐาน" (fallback เมื่อไม่มี/ไม่เชื่อทุ่นวัดลม) |
| `medalFlag`, `medalRatio` | เป็น Medal race หรือไม่ + ตัวคูณคะแนน |

## ทุ่น + จุด Start / Finish (比赛航标) — ส่วนสำคัญที่สุด

แต่ละจุดเป็น object ที่มี `position` + `navigationMarkType`:

| `position` | ความหมาย | `navigationMarkType` ที่ใช้ |
|---|---|---|
| `startA` | **เรือ Start** (起点船 / ปลายเส้น start ฝั่งเรือกรรมการ) — **บังคับต้องมี** | `SW` = Start Work-ship (อุปกรณ์บนเรือกรรมการ) |
| `startB` | **ปลายเส้น Start ด้านซ้าย / pin** (起点左侧) | `SD` = ทุ่นที่ติดอุปกรณ์ |
| `finishA` | **เรือ Finish** (终点船) — **บังคับต้องมี** | `FW` = Finish Work-ship |
| `finishB` | **ปลายเส้น Finish ด้านซ้าย / pin** (终点左侧) | `SD` |
| `point` | ทุ่นในเส้นทาง (ชื่อต้องตรงกับชื่อใน `searouteRole` เช่น `1`, `4s`, `4p`) | `SD` หรือ `FIXED` |

- **ทุกจุดเลือกได้ 2 แบบ:**
  - **ผูกกับอุปกรณ์** (`deviceCd`) → ตำแหน่งทุ่นมาจาก GPS ของอุปกรณ์แบบ realtime (ทุ่นลอย/ย้ายได้) — รายการอุปกรณ์มาจาก device pool ของรายการ (ยกเว้น `deviceType == "5"`)
  - **พิกัดตายตัว** `FIXED` → กรอกองศา + ลิปดา (`latDirection N/S`, `latA` องศา, `latB` ลิปดา) ระบบแปลงเป็นทศนิยม:
    `ทศนิยม = องศา + ลิปดา/60` (ติดลบถ้า S/W) ปัด 6 ตำแหน่ง; รับรูปแบบ `N7°48.5', E98°17.4'` หรือ `7.808,98.29` ก็ได้
- ถ้า startA กับ startB เป็นตำแหน่ง/อุปกรณ์เดียวกัน ระบบตัดตัวซ้ำออก (เส้น start กลายเป็นจุดเดียว) — เหมือนกันกับ finish
- ทุ่นแต่ละลูกมี `rollType` (left/right), `typeStyle` (รูปร่างไอคอน, ค่าเริ่มต้น square) และ `color` (ค่าเริ่มต้น `#607D8B`)
- **การตรวจก่อนบันทึก:** ชื่อทุ่นห้ามซ้ำ, ทุ่นแบบอุปกรณ์ต้องมี `deviceCd`, แบบ FIXED ต้องมีพิกัดในช่วงที่ถูกต้อง, ต้องมีเรือ start และเรือ finish, ทุ่นทุกลูกในเส้นทางต้องถูกเพิ่มแล้ว
- **เลือกเส้นทางได้หลายแบบต่อรอบ** (`searouteCdOptionList` "เส้นทางที่อาจใช้") — ระบบเพิ่ม/ลบช่องทุ่นให้อัตโนมัติตามชื่อทุ่นในทุกเส้นทางที่เลือก แล้วเลือก "เส้นทางปัจจุบัน" ตอนกด start
- **นำเข้าแบบข้อความ:** บรรทัดละ `ชื่อ=รหัสอุปกรณ์` หรือคั่นด้วย tab — คำที่รู้จักเช่น "起点船/起航线A/起点A" → startA, "起点左侧/起点标/起航线B/起点B" → startB (finish เหมือนกัน) อย่างอื่นถือเป็นทุ่นในเส้นทาง
- คัดลอกทุ่นจากรอบอื่นได้, ดาวน์โหลดเส้นทาง GPS ของทุ่นเป็น CSV/ZIP ได้
- API: `GET /match/race-searoute/page?raceCd=`, `PUT /match/race-searoute/update` (ส่ง `{raceCd, matchCd, searouteCd, searouteCdOptionlist, list:[…]}`), `PUT updateFreeMode`

## ทีมในรอบ (比赛参赛队)

เลือกทีมจากรุ่น (เลือกทั้งหมด / ตามเงื่อนไข เช่น รายการ sailNo หรือชื่อทีม), แก้ **อุปกรณ์ของรอบนี้** (คลิกที่รหัสอุปกรณ์),
กำหนด **สีของเรือ** (บังคับ), **คะแนนสุทธิก่อนรอบนี้**; ตรวจ sailNo ซ้ำ และทีมที่ไม่ได้ผูกอุปกรณ์

## ทุ่นวัดลม (比赛风力仪)

- ข้ามได้ถ้าไม่มีทุ่นวัดลม
- แต่ละตัว: `windInstrumentName`, `deviceCd`, และ **ต้องเลือก 1 ตัวเป็นตัวหลัก (主风力仪)** — `rollType` ในตารางนี้ใช้เป็นตัวบอกตัวหลัก
- ตัวหลักให้ทิศลมจริง (TWD) ที่ใช้คำนวณ laylines / VMG / leg type บนแผนที่ ถ้าไม่มีจะใช้ `windCog` ใน Info
- อุปกรณ์วัดลมเองตั้งค่าได้ที่หน้า Wind list: `step`, `heading` (ค่าชดเชยทิศ), **Kalman filter**, **Average** (ค่าเฉลี่ยถ่วงน้ำหนัก), **RTK**, เริ่ม/หยุด calibrate — แสดง TWD/TWS

## เรือเจ้าหน้าที่ (工作船设置)

ชื่อ + อุปกรณ์ + สี, นำเข้าแบบข้อความ, คัดลอกจากรอบอื่น — API `PUT /match/race/update-work-ship`

## เริ่มการแข่ง (启航设置)

Dialog **Start**: เลือก **เส้นทาง** ที่ใช้จริง + **เวลาออกตัว** (ตอนนี้ / 1, 3, 5, 10 นาที / N นาที) → `PUT /match/race/start`
มีอีกทางคือ **ตรวจจับการออกตัวอัตโนมัติ** (`race-auto-check-start`, "测试版" ยังเป็นเวอร์ชันทดสอบ): ใส่จำนวนเรือที่ลงน้ำจริง
แล้วระบบเสนอเวลาออกตัว → ปุ่ม "设置为起航时间" (ตั้งเป็นเวลาออกตัว)
ลำดับสถานะ: `ready` (`/race/ready`, เวลาเตรียม `reday-time`) → `start` → `finish` (`finish-time`) / `finish-and-copy` (จบแล้วสร้างรอบถัดไป)

## ตั้งค่าอุปกรณ์ (Device)

- **คำสั่งไปอุปกรณ์** (`device-command`): Reboot, Power off/on, **Upgrade firmware (OTA)**, Restart app, WiFi on/off,
  ซิงก์เวลา GPS, **ส่ง/ส่งซ้ำข้อมูลที่ค้างใน cache** (store-and-forward), Log on/off, เปลี่ยนความถี่ YB, ปิด SOS,
  **เปลี่ยนความถี่ส่ง GPS**, **ตั้งค่าการพักเครื่อง** (sleep เมื่อหยุดนิ่ง + ความถี่ส่งตอน sleep), ถามเวอร์ชัน, คำสั่งกำหนดเอง
- รายการอุปกรณ์แสดง: online/sleep/shutdown/offline, แบตเตอรี่, เวลา GPS, จำนวนจุด GPS, IP, SOS
- **ทุ่นอัตโนมัติ** (buoy list / buoy-control): arm/disarm, ระยะเตือน (alert distance), loiter distance (ลอยวนอยู่กับที่),
  ควบคุมด้วยมือ หน้า/หลัง/ซ้าย/ขวา/หยุด + ความเร็ว ผ่าน WebSocket (`device/all/getNettyWebsocketUrl`)
