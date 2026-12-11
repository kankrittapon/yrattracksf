# ADR-0002: รวม SailFish + sailfish-race-intelligence เป็นแพลตฟอร์ม Rust

- สถานะ: **Proposed** — ต้อง grill ก่อน
- รายละเอียดแผน: [rust-platform.md](../rust-platform.md)

## บริบท
- วันนี้เราพึ่ง SailFish สำหรับตั้งค่าการแข่ง, race kernel และแผนที่ ส่วน repo นี้ (Python FastAPI ~6,800 บรรทัด) ดึงข้อมูลจาก SailFish มาวิเคราะห์ต่อ
- เราจะมี Tracker ของตัวเอง (YRATRACKER) จึงต้องมี ingest และ race kernel ของเราเอง
- ผู้ใช้ต้องการ "Rust native เพื่อความเร็วในการทำงาน"

## การตัดสินใจ (ที่เสนอ)
สร้าง cargo workspace ใหม่ (`domain`, `course`, `geo`, `race-kernel`, `store`, `source-*`, bin `collector`/`api`/`ingest`)
ย้ายแบบ strangler ทีละส่วน โดยให้ Python รันคู่จนผ่าน parity test; frontend Next.js คงไว้
ใช้ crate `tracker-proto` ตัวเดียวกับ firmware

## ทางเลือกที่พิจารณา
1. เขียนใหม่ทั้งหมดทีเดียว — เสี่ยงกระทบวันแข่ง
2. คง Python แล้วเขียนเฉพาะส่วนหนัก (race kernel/replay/geo) เป็น Rust (เช่นผ่าน PyO3) — งานน้อยกว่ามาก ถ้าคอขวดอยู่แค่ตรงนั้น
3. Strangler เต็มรูป (ที่เสนอ)

## คำถามที่ต้องตอบก่อน Accept
- ตัวเลขเป้าของ "เร็ว" คืออะไร และวัด baseline แล้วหรือยัง (ระยะ 0)
- ทางเลือก 2 พอไหม
- Firebase RTDB อยู่ต่อหรือไม่
