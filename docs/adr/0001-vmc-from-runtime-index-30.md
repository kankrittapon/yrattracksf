# ADR-0001: อ่าน VMC จาก runtime index 30

- สถานะ: **Accepted** (2026-12-11)
- แทนที่: การตัดสินใจใน commit 9435797 (2026-07-30) ที่ใช้ index 27

## บริบท
`decoder.py` อ่าน `runtime[27]` เป็น `vmc_knots` โดยอ้างว่าเทียบกับ Ranking Board แล้ว
โค้ดหน้า track ของ SailFish (`appX.min.js` แตกแบบ static) map `[27] → maxSog`, `[30] → vmc`, `[40] → vmg`
และข้อมูลใน local DB 124,376 แถว: ค่าจาก index 27 ไม่เคยลดลงภายในรอบ ไม่เคยติดลบ และ ≥ SOG 99.96% = Max SOG สะสม

## การตัดสินใจ
อ่าน `vmc_knots` จาก `runtime[30]`

## ผลที่ตามมา
- ข้อมูลเก่าใน `vmc_knots` ยังเป็น Max SOG และกู้ค่าจริงไม่ได้ (ไม่มี raw runtime เหลือ) — ยังไม่ได้ตัดสินว่าจะล้างเป็น NULL หรือไม่
- ยังไม่ยืนยันว่า REST `getRaceDatas` ส่ง index 30 มาจริง (data-gaps G1); ถ้าว่าง หน้าจอจะแสดง "—"
- container collector ต้อง rebuild หลังจบการแข่ง
