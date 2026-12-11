# ADR-0004: Firmware ของ Tracker เขียนด้วย Rust (esp-hal)

- สถานะ: **Proposed** — skeleton อยู่ที่ `YRATRACKER` branch `firmware-skeleton`

## บริบท
MCU คือ ESP32-C3 (RISC-V) ควบคุม A7670SA ด้วย AT command ทางเลือกคือ ESP-IDF (C), Arduino, หรือ Rust (esp-hal 1.x ซึ่ง stable แล้ว)

## การตัดสินใจ (ที่เสนอ)
Rust `no_std` + esp-hal: logic ที่ไม่แตะฮาร์ดแวร์อยู่ใน `tracker-core` (test บน PC), รูปแบบข้อมูลอยู่ใน `tracker-proto`
ซึ่ง server Rust ใช้ crate เดียวกัน ([ADR-0002](0002-rust-native-platform.md))

## ผลที่ตามมา
- ข้อดี: test ได้ก่อนบอร์ดมา, protocol ไม่มีวันไม่ตรงกันระหว่างอุปกรณ์กับ server, ภาษาเดียวทั้งระบบ
- ข้อเสีย: ตัวอย่างสำหรับ A7670/TLS/OTA ใน Rust น้อยกว่า ESP-IDF; OTA ต้องประกอบเองจาก crate ของ esp-rs [ยังไม่ยืนยัน crate ที่จะใช้]
- ต้องตัดสินว่าเมื่อไรจะย้ายจาก loop ธรรมดาไป async (embassy)
