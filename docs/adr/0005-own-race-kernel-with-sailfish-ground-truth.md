# ADR-0005: Race kernel ของเราเอง ทดสอบกับผลของ SailFish

- สถานะ: **Proposed**
- อ้างอิง: [sailfish/06-runtime-fields.md](../sailfish/06-runtime-fields.md), [data-gaps](../data-gaps.md) G1–G3

## บริบท
การตัดสินอ้อมทุ่น, OCS, อันดับ, DTF/DTL เกิดที่ server ของ SailFish แล้วส่งผลมาใน runtime row (index 9, 14, 15, 24, 25, 31)
และ event `BUOY_DATA` / `RACE_CONTROL` ทาง WebSocket — ถ้าเลิกใช้ SailFish เราต้องมี kernel เอง

## การตัดสินใจ (ที่เสนอ)
เขียน `race-kernel` เป็น state machine ต่อเรือ (target mark → rounding ตาม port/starboard/gate/Lng/Lat → leg ถัดไป → finish)
ทดสอบแบบ replay: ป้อน telemetry ที่เราเก็บไว้ แล้วเทียบกับผลของ SailFish ในรอบเดียวกัน (อันดับ, เวลาอ้อมทุ่น, OCS) เป็นเกณฑ์ผ่าน

## ผลที่ตามมา
- ต้องเก็บ ground truth ระหว่าง/หลังแข่ง (G1–G3) ก่อนเริ่มเขียนจริง
- ความแม่นถูกจำกัดด้วย GPS ของอุปกรณ์ (L76K ไม่มี RTK — ดู [hardware-assessment](../tracker/hardware-assessment.md))
