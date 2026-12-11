# SailFish (saill.cn) — เอกสารวิเคราะห์

วิเคราะห์ระบบ SailFish ที่เราใช้อยู่ (tenant 139) เพื่อเป็นข้อมูลสำหรับทำระบบของเราเอง
ศัพท์ที่ใช้ทั้งหมดอยู่ใน [`CONTEXT.md`](../../CONTEXT.md) · ข้อมูลดิบ (เมนู, API 671 ตัว, selector, ภาพหน้าจอ) อยู่ใน [`sailfish-site-map/`](../../sailfish-site-map/README-TH.md)

| ไฟล์ | เนื้อหา |
|---|---|
| [01-data-model.md](01-data-model.md) | Match → Class → Team, Race และสิ่งที่ผูกกับ Race |
| [02-match-wizard-and-venue.md](02-match-wizard-and-venue.md) | wizard 5 ขั้นของการสร้าง Match และการเลือก Venue |
| [03-course-definition.md](03-course-definition.md) | **การกำหนดสนาม**: course string, template, leg type, mark, rounding |
| [04-race-setup.md](04-race-setup.md) | ตั้งค่ารอบ: ทุ่น start/finish, ทีม, ทุ่นวัดลม, เรือเจ้าหน้าที่, เริ่มแข่ง, คำสั่งอุปกรณ์ |
| [05-track-rendering-and-replay.md](05-track-rendering-and-replay.md) | หน้า Live/Replay, เรขาคณิตสนาม (gate, laylines), WebSocket, การสร้าง Replay |
| [06-runtime-fields.md](06-runtime-fields.md) | ความหมายของแต่ละ index ใน runtime row |

ข้อจำกัดของข้อมูล: วิเคราะห์จากโค้ด frontend เท่านั้น สิ่งที่อยู่บน server และยังไม่ได้เก็บ อยู่ใน [data-gaps](../data-gaps.md)
