# สร้างรายการแข่งขันและเลือกสนาม

> ที่มา: วิเคราะห์แบบ static จาก bundle ของ `sf-admin` และ `appX.min.js` (แตกด้วย `tools/sf-site-map/unpack_hippo.py`) — ไม่ได้ยิง request ไป saill.cn ข้อมูลดิบและหลักฐานอยู่ใน [`sailfish-site-map/`](../../sailfish-site-map/README-TH.md)


ปุ่ม **Add** ในหน้า Match list เปิด wizard (`views/match/match/dialogs/step`) ทีละหน้า
"保存并进入下一页" (บันทึกแล้วไปหน้าถัดไป) — แต่ละขั้นต้องมีข้อมูลอย่างน้อย 1 แถวถึงไปต่อได้
และสถานะขั้นที่ทำถึงถูกเก็บด้วย `PUT /match/match/update-step`

| ขั้น | เนื้อหา | ฟิลด์หลัก | API |
|---|---|---|---|
| 1. 赛事信息 ข้อมูลรายการ | ชื่อ, โลโก้, วันเริ่ม-จบ, ประเทศ, เมือง, สถานที่, **พิกัดสนาม**, YB data URL, Results URL, SOS email (หลายอันคั่น `,`), เผยแพร่บนเว็บทางการหรือไม่ | `matchName, matchLogo, matchStart, matchEnd, country, city, address, centerLng, centerLat, ybUrl, resultUrl, sosEmail, isPublic` | `POST /match/match/create`, `PUT /match/match/update` |
| 2. 航线列表 เส้นทาง | แม่แบบเส้นทางของรายการ (ดู [03](03-course-definition.md)) | `searouteName, searouteRole, firstLegType, dataAnalysisSearouteRoleCd, searouteSpecialPointNames` | `/match/match-searoute/*`, คลังมาตรฐาน `/match/standard-searoute/page`, คัดลอกจากรายการอื่น `copy-searoute-from-ohter-match` |
| 3. 赛事设备 อุปกรณ์ | ใส่รหัสอุปกรณ์หลายตัวคั่นด้วยการขึ้นบรรทัดใหม่, หมายเหตุ, ส่งออก "ตารางจับคู่อุปกรณ์" (จีน/อังกฤษ) | `deviceCd, deviceType, note` | `/match/match-device-pool/*` |
| 4. 赛事级别 รุ่นเรือ | ชื่อรุ่น, จำนวนรอบสูงสุดที่วางแผน, หมวด (level-classify), จำนวนทีม, **นำเข้าไฟล์ ODF** | `levelName, roundsTotal, levelClassifyCd, teamCount` | `/match/match-level/*`, `import-odf` |
| 5. 参赛队 ทีม | ทีม/sailNo/อุปกรณ์ default/ประเทศ/ไอคอนเส้นทาง/3D model/ext1-2, **นำเข้า Excel** (มีเทมเพลต 3 แบบรวม IOC), แก้หลายทีมพร้อมกัน (อุปกรณ์, ข้อมูล, ไอคอน, 3D, ประเทศ) | `levelCd, teamName, sailNo, deviceCd, teamArea, typeStyle, model, ext1, ext2` | `/match/match-level-team/*`, `import`, `import-device`, `batch-update-team` |

### การเลือกสนาม (พิกัดศูนย์กลาง)

- ปุ่ม "地图选择" เปิด dialog แผนที่ **Leaflet** ใช้ tile **Bing** ผ่าน CDN ของ SailFish:
  `http://{s}.sfcdn.cn/tiles/bing/{z}/{x}/{y}.png` (EPSG:3857, zoom เริ่ม 7)
- คลิกแผนที่ → ย้าย marker → กดยืนยัน → `centerLng/centerLat` ปัด 6 ตำแหน่ง
  (ค่าเริ่มต้นถ้ายังไม่มี = 36.109111, 120.375866 คือชิงเต่า)
- มีปุ่มไปตำแหน่งปัจจุบัน (`navigator.geolocation`) และตรวจช่วง lng −180..180 / lat −90..90
- **สำคัญ:** จุดนี้เป็นแค่ศูนย์กลางของรายการ **ไม่ใช่** ตำแหน่งทุ่น — ไม่มีการวาดสนามบนแผนที่ใน admin เลย
