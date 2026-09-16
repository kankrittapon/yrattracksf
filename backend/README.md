# Backend — ai-brain

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[test]"
Copy-Item .env.example .env
pytest
uvicorn app.main:app --reload
```

`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` และ SailFish credentials ต้องตั้งใน
`.env` จริง ห้ามส่งค่าเหล่านี้ไป Frontend

## Deploy ด้วย Docker

```bash
cp .env.example .env
# เติม secret ด้วย editor บน ai-brain
docker compose up -d --build
docker compose ps
docker compose logs -f sailfish-collector
```

Container bind Uvicorn ที่ `127.0.0.1:8000` ผ่าน host network เพื่อไม่เปิดพอร์ต
บน LAN/public interface

## Cloudflare Tunnel (ingress)

เดิมใช้ `tailscale serve` (tailnet-only) — ย้ายมา Cloudflare Tunnel แล้ว เพราะ
ต้องการให้ backend เข้าถึงได้จากอินเทอร์เน็ตสาธารณะ (Vercel frontend ไม่ได้อยู่ใน
tailnet) โดยพึ่ง Firebase admin auth เป็นชั้นป้องกันแทนการจำกัดเครือข่าย

บน `ai-brain` — service `sailfish-cloudflared` ใน `docker-compose.yml` จัดการให้
อัตโนมัติ (แค่ต้องตั้ง `CLOUDFLARE_TUNNEL_TOKEN` ใน `.env` ให้ถูก):

```bash
docker compose up -d sailfish-cloudflared
docker compose logs sailfish-cloudflared   # หา "Updated to new configuration"
```

Public Hostname route (hostname → `http://localhost:8000`) ตั้งอยู่ใน Cloudflare
Zero Trust dashboard ไม่ใช่ในโค้ด/compose file — เช็ค/แก้ตรงนั้น ไม่ใช่ในเครื่องนี้

จากนั้นใช้ hostname ที่ตั้งไว้เป็น `NEXT_PUBLIC_CONTROL_API_URL` บน Vercel

**Tailscale ยังรันอยู่บนเครื่องนี้และห้ามปิด/ถอด** — ใช้สำหรับ SSH/remote access
ของ `ai-brain` เองและ service อื่นที่ไม่เกี่ยวกับ backend นี้ (เช่น `hermes-research`
บนพอร์ต 8100) เช็คแล้วว่า `tailscale serve`/`tailscale funnel` ไม่ได้ proxy พอร์ต
8000 อีกต่อไป (`tailscale serve status` / `tailscale funnel status`)

## Admin authorization

Backend ตรวจ JWT จาก Supabase แล้วอ่าน role จาก `public.profiles` ผ่าน
service-role key ทุก control request ไม่เชื่อ `user_metadata`

ตั้ง Admin ครั้งแรกใน Supabase SQL editor:

```sql
update public.profiles
set role = 'admin'
where email = 'admin@example.com';
```

## Live token

Collector พยายามค้น token ใน response ของ `getRace` ก่อน หาก SailFish ไม่ส่ง field
ที่ตรวจพบ ให้ตั้ง `SAILFISH_LIVE_TOKEN` ชั่วคราว แต่ token อาจหมดอายุ จึงต้องจับ
endpoint ออก token เพื่อทำ refresh อัตโนมัติก่อน Production

## Operational checks

```bash
curl http://127.0.0.1:8000/health
docker inspect --format '{{json .State.Health}}' sailfish_collector
docker compose logs sailfish-cloudflared --tail=50
```
