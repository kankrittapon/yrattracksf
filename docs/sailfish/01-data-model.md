# โมเดลข้อมูล Match / Race ของ SailFish

> ที่มา: วิเคราะห์แบบ static จาก bundle ของ `sf-admin` และ `appX.min.js` (แตกด้วย `tools/sf-site-map/unpack_hippo.py`) — ไม่ได้ยิง request ไป saill.cn ข้อมูลดิบและหลักฐานอยู่ใน [`sailfish-site-map/`](../../sailfish-site-map/README-TH.md)


```text
Match (赛事)  matchCd
├── ข้อมูลทั่วไป + จุดศูนย์กลางสนาม (centerLat/centerLng)
├── Searoute (航线) ×N         ← "แม่แบบเส้นทาง" ระดับรายการ เช่น 1-4s/4p-1-2-3
├── Device pool (赛事设备)     ← อุปกรณ์ทุกตัวที่ใช้ในรายการ (เรือ, ทุ่น, เรือกรรมการ, วัดลม)
├── Level (级别) ×N            ← รุ่นเรือ เช่น ILCA6, Optimist (roundsTotal, teamCount, ODF import)
└── Team (参赛队) ×N           ← ชื่อทีม, sailNo, defaultDeviceCd, ประเทศ, ไอคอน, 3D model, ext1/ext2
        │
        ▼
Race (比赛)  raceCd = 1 รอบ (level + rounds เช่น "Optimist R10")
├── Info: mode, raceType, groupName, openFlag, workShip, windCog, medalFlag/medalRatio
├── Race-searoute (比赛航标) ← ทุ่น/จุด start-finish จริงของรอบนี้ ผูกกับ device หรือพิกัดตายตัว
├── Race-team (比赛参赛队)   ← ทีมที่ลงรอบนี้ + deviceCd ของรอบนี้ + สี + คะแนนสะสม
├── Wind instrument (比赛风力仪) ← ทุ่นวัดลม, ต้องมี "主风力仪" (ตัวหลัก) 1 ตัว
├── Work ship (工作船)       ← เรือเจ้าหน้าที่/กรรมการที่จะแสดงบนแผนที่
├── View config (2D轨迹画面配置) ← ตั้งค่าการแสดงผลแผนที่ของรอบนี้
└── status: 10 = ยังไม่เริ่ม/พร้อม, 50 = กำลังแข่ง, 99 = จบแล้ว
```
