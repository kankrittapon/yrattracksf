# ADR-0003: โมเดลสนาม 3 ชั้นแบบ SailFish

- สถานะ: **Proposed**
- อ้างอิง: [sailfish/03-course-definition.md](../sailfish/03-course-definition.md)

## บริบท
SailFish แยก **Course template** (คลังกลาง) → **Course ของ Match** → **Mark ของ Race** และเลือก current course ตอนเริ่ม
ทำให้ย้ายทุ่น/เปลี่ยนอุปกรณ์ได้โดยไม่แก้ลำดับ และ Race หนึ่งเตรียมหลาย course ได้ (เปลี่ยนตามลม)

## การตัดสินใจ (ที่เสนอ)
ใช้โมเดลเดียวกัน และ **ใช้ course string ไวยากรณ์เดียวกับ SailFish** (`-` ลำดับ, `/` gate, Start/Finish เติมเอง, normalize แบบเดียวกัน)
เพื่อนำเข้า course จาก SailFish ได้ตรงๆ; รหัส leg type `0/1/2/4` และ rounding `left/right/Lng/Lat` ใช้ค่าเดียวกัน

## คำถามที่ต้องตอบ
- ความหมายจริงของ rounding แบบ Lng/Lat (CONTEXT: ความกำกวมที่ยังเปิด)
- เก็บ course string อย่างเดียว หรือเก็บแบบ normalized (ตาราง leg) ด้วย
- Course ที่ถูกใช้แล้วล็อกเหมือน SailFish (`raceUsedFlag`) หรือทำ versioning
